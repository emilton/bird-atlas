"""Resolve physical ALSA inputs to persistent station IDs and supervise their recorders."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import tempfile

PRIMARY = "primary"
BASE = Path("/microphones")
PRIMARY_CONFIG = Path("/config/config.yaml")
workers = {}


def discover(sound=Path("/dev/snd"), proc=Path("/run/atlas-asound")):
    aliases = {}
    # Physical port distinguishes even identical microphones with cloned serial numbers.
    for link in sorted((sound / "by-path").glob("*")):
        aliases.setdefault(link.resolve().name, link.name)
    cards = dict(re.findall(r"^\s*(\d+)\s+\[[^\]]+\]\s*:[^\n]*? - (.+)$",
                            (proc / "cards").read_text() if (proc / "cards").exists() else "", re.M))
    devices = {}
    for node in sorted(sound.glob("pcmC*D*c")):
        match = re.fullmatch(r"pcmC(\d+)D(\d+)c", node.name)
        if not match:
            continue
        card, pcm = match.groups()
        port = aliases.get("controlC" + card)
        card_id = proc / ("card" + card) / "id"
        if not card_id.exists():
            continue
        alsa_id = card_id.read_text().strip()
        identity = (port or alsa_id) + "/" + pcm
        ident = sha256(identity.encode()).hexdigest()[:16]
        name = cards.get(card, alsa_id)
        info = proc / ("card" + card) / ("pcm" + pcm + "c") / "info"
        label = re.search(r"^name: (.+)$", info.read_text() if info.exists() else "", re.M)
        devices[ident] = dict(label=name, detail=(label[1] if label else "Capture") + " · " + (port or alsa_id),
                              selector=f":{card},{pcm}",
                              capture=f"plughw:{card},{pcm}")
    return devices


def display_devices(devices):
    """Describe the Mac's alternate capture routes without changing device IDs."""
    result = {ident: dict(device) for ident, device in devices.items()}
    digital = {d["detail"].split(" · ", 1)[-1] for d in result.values()
               if d["label"] == "Apple T2 Audio" and d["detail"].startswith("Digital Mic · ")}
    for device in result.values():
        if device["label"] != "Apple T2 Audio":
            continue
        if device["detail"].startswith("Digital Mic · "):
            device["label"] = "Mac built-in microphone"
            device["detail"] = "Default built-in Mac input · " + device["detail"].split(" · ", 1)[-1]
        elif device["detail"].startswith("Codec Input · "):
            device["label"] = "Mac alternate audio input"
            device["alternative"] = device["detail"].split(" · ", 1)[-1] in digital
    return result


def load():
    try:
        return json.loads((BASE / "stations.json").read_text())
    except FileNotFoundError:
        return {PRIMARY: {"name": "Camera microphone", "enabled": True}}


def save(config):
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=BASE, mode="w", delete=False) as out:
        try:
            json.dump(config, out)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, BASE / "stations.json")
        finally:
            Path(out.name).unlink(missing_ok=True)


def stop_worker(ident):
    worker = workers.pop(ident, None)
    if not worker or worker["process"].poll() is not None:
        return
    process = worker["process"]
    # Each recorder owns a session. Stop its capture/decoder children too.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=25)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    else:
        # A clean parent exit must not leave an orphaned audio decoder running.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def start_worker(ident, device, profile, *, embedded=False):
    from recorder import apply_thresholds, configure, inputs, write_config
    import yaml
    env = os.environ.copy()
    env.pop("XDG_CONFIG_HOME", None)
    if ident == PRIMARY:
        path = PRIMARY_CONFIG
        data = Path("/data")
        sources, streams = inputs("camera", Path("/inputs/camera-url"), "")
        configure(path, data, profile, sources, streams)
        port = 8080
    else:
        root = BASE / ident
        data = root / "data"
        (data / "clips").mkdir(parents=True, exist_ok=True)
        conf = root / ".config/birdnet-go"
        conf.mkdir(parents=True, exist_ok=True)
        path = conf / "config.yaml"
        primary = yaml.safe_load(PRIMARY_CONFIG.read_text())
        sources, streams = inputs("alsa", None, device["selector"])
        configure(path, data, profile, sources, streams)
        cfg = yaml.safe_load(path.read_text())
        for key in ("models", "birdnet"):
            cfg[key] = primary[key]
        for key in ("dynamicthreshold", "falsepositivefilter", "privacyfilter", "dogbarkfilter",
                    "daylightfilter", "modelconsensus", "interval"):
            if key in primary["realtime"]:
                cfg["realtime"][key] = primary["realtime"][key]
        for key in ("include", "exclude"):
            cfg["realtime"]["species"][key] = primary["realtime"]["species"].get(key, [])
        apply_thresholds(cfg, profile)
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        cfg.setdefault("webserver", {})["port"] = str(port)
        write_config(path, cfg)
        env.update(HOME=str(root), XDG_DATA_HOME=str(data), XDG_CONFIG_HOME=str(root / ".config"))
    if embedded:
        # A separate configuration preserves the full-mode model selection.
        cfg = yaml.safe_load(path.read_text())
        cfg.setdefault("models", {})["enabled"] = ["birdnet"]
        path = path.with_name("embedded.yaml")
        write_config(path, cfg)
    process = subprocess.Popen(["birdnet-go", "--config", str(path), "realtime"], cwd=data, env=env,
                               start_new_session=True)
    workers[ident] = {"process": process, "port": port, "device": device and device["selector"]}


def reconcile(config, devices, held, profile, mode=None, *, paused=False):
    mode = mode or {"embedded": False}
    desired = {}
    for ident, station in config.items():
        device = devices.get(ident)
        wanted = (not paused and station["enabled"] and (ident == PRIMARY or (device and ident not in held))
                  and (not mode["embedded"] or ident == mode["microphone"]))
        if wanted:
            desired[ident] = device
    # Stop excluded inputs before starting another, including when the saved
    # selection occurs first in the input list.
    for ident in list(workers):
        device = devices.get(ident)
        worker = workers.get(ident)
        if worker and (ident not in desired or worker["process"].poll() is not None
                       or worker["device"] != (device and device["selector"])):
            stop_worker(ident)
    for ident, device in desired.items():
        if ident not in workers:
            try:
                if mode["embedded"]:
                    start_worker(ident, device, profile, embedded=True)
                else:
                    start_worker(ident, device, profile)
            except (ValueError, OSError, RuntimeError) as error:
                print(f"Could not start {ident}: {error}", flush=True)
