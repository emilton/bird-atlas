"""Apply the station detector profile and the selected audio input on every start."""
import argparse
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

import yaml
import detector_settings
from recorder_config import station_config


def inputs(driver, camera_file, device):
    if driver == "alsa":
        if not device.strip():
            raise ValueError("Set BIRD_ATLAS_ALSA_DEVICE to the capture device name.")
        return [{"name": "Station microphone", "device": device, "samplerate": 48000, "gain": 0}], []
    if driver != "camera":
        raise ValueError("Choose camera or alsa for BIRD_ATLAS_AUDIO_DRIVER.")
    try:
        url = camera_file.read_text().strip()
    except OSError:
        raise ValueError("Place the camera stream URL in the recorder's inputs/camera-url file.") from None
    try:
        parsed = urlsplit(url)
        kind = {"rtsp": "rtsp", "rtsps": "rtsp", "http": "http", "https": "http"}[parsed.scheme]
        if not parsed.hostname or any(c.isspace() for c in url):
            raise ValueError
        _ = parsed.port
    except (ValueError, KeyError):
        raise ValueError("Expected a complete RTSP(S) or HTTP(S) audio stream URL in inputs/camera-url.") from None
    stream = {"name": "Security camera", "enabled": True, "type": kind, "url": url}
    if kind == "rtsp":
        stream.update(transport="tcp", mediaMode="full-stream")
    return [], [stream]


def apply_thresholds(cfg, profile):
    cfg["birdnet"].update(overlap=profile["overlap_s"], threshold=profile["threshold"])
    species = cfg["realtime"]["species"]
    overrides = species.get("config") or {}
    for name, options in list(overrides.items()):
        options.pop("threshold", None)
        if not options:
            del overrides[name]
    for name, cutoff in profile["species_thresholds"].items():
        overrides.setdefault(name.lower(), {})["threshold"] = cutoff
    species["config"] = overrides


def native_profile(cfg):
    overrides = cfg["realtime"]["species"].get("config") or {}
    return {"window_s": 3, "overlap_s": cfg["birdnet"]["overlap"], "threshold": cfg["birdnet"]["threshold"],
            "species_thresholds": {name.lower(): options["threshold"] for name, options in overrides.items()
                                   if "threshold" in options}}


def sync_native(path):
    cfg = yaml.safe_load(path.read_text())
    previous = native_profile(cfg)
    if not detector_settings.location().exists():
        detector_settings.write(previous)
        return
    saved = detector_settings.read()
    wanted = {**saved, "species_thresholds": {key.lower(): v for key, v in saved["species_thresholds"].items()}}
    if previous != wanted:
        apply_thresholds(cfg, saved)
        write_config(path, cfg)


def configure(path, data, profile, sources, streams):
    desired = station_config(data, profile, sources=sources, streams=streams)
    if path.exists():
        # BirdNET expands the config with defaults and private generated keys.
        # Preserve those while replacing this station's input and detector settings.
        cfg = yaml.safe_load(path.read_text())
        rt = cfg["realtime"]
        rt["audio"].update(source="", sources=sources)
        rt["rtsp"].update(streams=streams, urls=[])
        apply_thresholds(cfg, profile)
    else:
        cfg = desired
        # Only processes in the private recorder network namespace use audio health.
        cfg["security"] = {"allowsubnetbypass": {"enabled": True, "subnet": "127.0.0.1/32"}}
    write_config(path, cfg)


def write_config(path, cfg):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            yaml.safe_dump(cfg, tmp, sort_keys=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync-native", type=Path, metavar="CONFIG",
                        help="sync the Atlas detector profile before an existing recorder starts")
    args = parser.parse_args()
    if args.sync_native:
        sync_native(args.sync_native)
        raise SystemExit(0)
    try:
        sources, streams = inputs(os.getenv("BIRD_ATLAS_AUDIO_DRIVER", "camera"),
                                  Path("/inputs/camera-url"), os.getenv("BIRD_ATLAS_ALSA_DEVICE", ""))
    except ValueError as err:
        raise SystemExit(str(err))
    path = Path("/config/config.yaml")
    configure(path, Path("/data"), detector_settings.read(), sources, streams)
    # The recorder image manages its own XDG configuration under /config.
    os.environ.pop("XDG_CONFIG_HOME", None)
    os.execvp("birdnet-go", ["birdnet-go", "--config", str(path), "realtime"])
