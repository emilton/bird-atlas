"""Commission the Raspberry Pi SC0366 and prepare the station's native capture config."""
import argparse
from array import array
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave


HERE = Path(__file__).resolve().parent
CARD_NAME = "RPi Codec Zero"
RATE = 48000
# Unmodified files from raspberrypi/Pi-Codec, revision recorded in README.md.
PRESETS = {
    "mic": ("Codec_Zero_OnboardMIC_record_and_SPK_playback.state",
            "cb2509364b33bfb208fcf0b4c8e44158579ec535a54e9cbe61888a86a4d78b2c"),
    "stereo": ("Codec_Zero_StereoMIC_record_and_HP_playback.state",
               "0693488ba6b52f50fd89c94df87a28931d0591a08c7611625e17beaace53dd1d"),
}


def capture_card(listing):
    pattern = rf"^card \d+: (\w+) \[{re.escape(CARD_NAME)}\], device 0:"
    cards = re.findall(pattern, listing, re.MULTILINE)
    if len(cards) != 1:
        raise ValueError(f"Expected one SC0366 capture card named '{CARD_NAME}' at device 0. "
                         "Check arecord -l, the HAT connection and the boot overlay.")
    return cards[0]


def restore(card, preset):
    filename, checksum = PRESETS[preset]
    data = (HERE / filename).read_bytes()
    if sha256(data).hexdigest() != checksum:
        raise ValueError(f"Mixer preset checksum failed for {filename}")
    # ALSA may suffix a card ID on a system with a name collision.
    header = f"state.{card} {{".encode()
    with tempfile.NamedTemporaryFile() as state:
        state.write(data.replace(b"state.Zero {", header, 1))
        state.flush()
        alsactl = shutil.which("alsactl") or "/usr/sbin/alsactl"
        subprocess.run([alsactl, "-I", "-f", state.name, "restore", card], check=True)


def check_wav(path, channels, seconds):
    minimum = [32767] * channels
    maximum = [-32768] * channels
    frames = 0
    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (RATE, 2, channels):
            raise ValueError("Unexpected WAV format")
        while chunk := wav.readframes(8192):
            if len(chunk) % (channels * 2):
                raise ValueError("Incomplete PCM frame")
            samples = array("h", chunk)
            if sys.byteorder != "little":
                samples.byteswap()
            frames += len(samples) // channels
            for ch in range(channels):
                values = samples[ch::channels]
                minimum[ch] = min(minimum[ch], min(values))
                maximum[ch] = max(maximum[ch], max(values))
    if frames != RATE * seconds:
        raise ValueError(f"Expected {RATE * seconds} frames, received {frames}")
    print(f"{frames} frames at {RATE} Hz. Channel sample ranges (full scale -32768 to 32767):",
          list(zip(minimum, maximum)))
    # The enclosure's jack is MIC2, routed to the left channel in the stereo preset.
    if minimum[0] == maximum[0]:
        raise ValueError("Flat microphone signal. Check MIC2 routing, plug and bias.")


def record(card, output, channels, seconds):
    if output.exists():
        raise FileExistsError(f"Choose a new WAV path. {output} already exists.")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        wav = Path(temp) / "capture.wav"
        subprocess.run(["arecord", "--fatal-errors", "-D", f"plughw:CARD={card},DEV=0",
                        "-f", "S16_LE", "-r", str(RATE), "-c", str(channels), "-d", str(seconds),
                        "-t", "wav", str(wav)], check=True, timeout=seconds + 10)
        check_wav(wav, channels, seconds)
        os.link(wav, output)  # Publish only a complete take, without overwriting an earlier one.
    print(f"Saved {output}. Listen for the test sound at the external microphone.")


def configure(kit, data, output, *, managed=False):
    kit = kit.resolve()
    if not (kit / "bin/birdnet-go").is_file() or not (kit / "station.py").is_file():
        raise ValueError("Pass --kit pointing to the extracted BirdNET Pi kit.")
    sys.path.insert(0, str(kit))
    import station
    import detector_settings
    from recorder_config import station_config
    import mqtt_setup

    worker_setting = os.environ.get("BIRD_ATLAS_RECORDER_THREADS")
    if worker_setting is not None and not re.fullmatch(r"[1-4]", worker_setting):
        raise ValueError("BIRD_ATLAS_RECORDER_THREADS must be an integer from 1 to 4.")
    threads = int(worker_setting) if worker_setting is not None else 3
    profile = detector_settings.read()
    data = data.resolve()
    config = station_config(data, profile, streams=[], sources=[
        {"name": "Codec Zero microphone", "device": CARD_NAME, "samplerate": RATE, "gain": 0}
    ], model={"backend": "onnx", "threads": threads, "modelpath": str(station.DATA / "BirdNET_INT8_ARM.onnx"),
              "labelpath": str(station.LABELS), "onnxruntimepath": str(station.ort_path()),
              "rangefilter": {"modelpath": str(station.DATA / "BirdNET_MData_V2.onnx")}})
    data.mkdir(parents=True, exist_ok=True)
    mqtt_profile = mqtt_setup.read_profile()
    mqtt_setup.apply(config, mqtt_profile)
    if managed:
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if output.is_file():
            # BirdNET expands the file to YAML and adds its own keys on startup.
            # Only the thresholds belong to the atlas settings page.
            import yaml
            previous = yaml.safe_load(output.read_text())
            # The embedded recorder owns one local input. Home-hub cameras and
            # additional capture devices must never become dependencies here.
            rt = previous["realtime"]
            sources = config["realtime"]["audio"]["sources"]
            input_changed = (rt["audio"].get("source", "") != "" or rt["audio"].get("sources") != sources
                             or bool(rt.get("rtsp", {}).get("streams")) or bool(rt.get("rtsp", {}).get("urls")))
            rt["audio"].update(source="", sources=sources)
            rt.setdefault("rtsp", {}).update(streams=[], urls=[])
            models_changed = previous.get("models", {}).get("enabled") != ["birdnet"]
            previous.setdefault("models", {})["enabled"] = ["birdnet"]
            mqtt_changed = mqtt_setup.apply(previous, mqtt_profile)
            birdnet = previous["birdnet"]
            workers_changed = worker_setting is not None and birdnet.get("threads") != threads
            overrides = previous["realtime"]["species"].get("config") or {}
            previous["realtime"]["species"]["config"] = overrides
            thresholds = config["realtime"]["species"]["config"]
            if (not input_changed and not models_changed and not mqtt_changed and not workers_changed and birdnet["threshold"] == profile["threshold"] and birdnet["overlap"] == profile["overlap_s"]
                    and {k: v["threshold"] for k, v in overrides.items() if "threshold" in v}
                    == {k: v["threshold"] for k, v in thresholds.items()}):
                return
            birdnet.update(threshold=profile["threshold"], overlap=profile["overlap_s"])
            if worker_setting is not None:
                birdnet["threads"] = threads
            for name, options in list(overrides.items()):
                if name not in thresholds:
                    options.pop("threshold", None)
                    if not options:
                        del overrides[name]
            for name, values in thresholds.items():
                overrides.setdefault(name, {}).update(values)
            with tempfile.NamedTemporaryFile(dir=output.parent, mode="w", delete=False) as tmp:
                try:
                    yaml.safe_dump(previous, tmp, sort_keys=False)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, output)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            sync_directory(output.parent)
            return
    with tempfile.NamedTemporaryFile(dir=output.parent, mode="w") as temp:
        json.dump(config, temp, indent=2)  # JSON is valid YAML in the kit's config loader.
        temp.write("\n")
        temp.flush()
        os.fsync(temp.fileno())
        os.link(temp.name, output)
    sync_directory(output.parent)
    print(f"Created {output}. Database and clips will be under {data}.")


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="identify the SC0366 on ALSA's capture list")
    check.add_argument("--wait", type=int, choices=range(0, 16), default=0, metavar="SECONDS",
                       help="allow ALSA card registration to finish at boot (0–15 seconds)")
    mixer = commands.add_parser("mixer", help="restore one official mixer preset to the Codec Zero")
    mixer.add_argument("preset", choices=PRESETS)
    mixer.add_argument("--card-file", type=Path, help="publish the selected ALSA card ID for the OLED")
    capture = commands.add_parser("record", help="check capture continuity and save a WAV")
    capture.add_argument("wav", type=Path)
    capture.add_argument("--stereo", action="store_true", help="test both channels with the stereo mixer")
    capture.add_argument("--seconds", type=int, default=10)
    cfg = commands.add_parser("configure", help="write a new BirdNET-Go configuration for the Pi kit")
    cfg.add_argument("output", type=Path, help="a new .yaml file")
    cfg.add_argument("--kit", type=Path, default=HERE.parent)
    cfg.add_argument("--data", type=Path, default=Path.home() / ".local/share/bird-atlas")
    cfg.add_argument("--managed", action="store_true", help="refresh the station profile in a service-owned config")
    args = parser.parse_args()
    if args.command == "configure":
        if args.output.suffix.lower() not in (".yaml", ".yml"):
            parser.error("Choose a .yaml or .yml configuration file.")
        configure(args.kit, args.data, args.output, managed=args.managed)
        return
    if args.command == "record" and not 1 <= args.seconds <= 300:
        parser.error("Choose a capture duration from 1 to 300 seconds.")
    deadline = time.monotonic() + getattr(args, "wait", 0)
    while True:
        try:
            listing = subprocess.check_output(["arecord", "-l"], env={**os.environ, "LC_ALL": "C"}, text=True)
            card = capture_card(listing)
            break
        except (ValueError, subprocess.CalledProcessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)
    print(f"{CARD_NAME} capture device: plughw:CARD={card},DEV=0", flush=True)
    if args.command == "mixer":
        restore(card, args.preset)
        if args.card_file:
            args.card_file.write_text(card + "\n")
    elif args.command == "record":
        record(card, args.wav, 2 if args.stereo else 1, args.seconds)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, wave.Error, subprocess.SubprocessError) as error:
        sys.exit(str(error))
