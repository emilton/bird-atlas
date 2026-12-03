"""Read the station's hardware, service and workload state on demand."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from urllib.request import urlopen

PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
_previous_cpu = None


def contents(path):
    try:
        return path.read_text().strip().rstrip("\0")
    except (OSError, UnicodeError):
        return ""


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def cpu_ticks():
    fields = contents(PROC / "stat").partition("\n")[0].split()
    if fields[:1] != ["cpu"] or len(fields) < 9:
        return None
    ticks = [int(v) for v in fields[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


def cpu_percent(first, last):
    if not first or not last or last[0] <= first[0]:
        return None
    return round(100 * (1 - (last[1] - first[1]) / (last[0] - first[0])), 1)


def board_cpu():
    global _previous_cpu
    now = time.monotonic()
    ticks = cpu_ticks()
    if _previous_cpu and 1 <= now - _previous_cpu[0] <= 45:
        percent = cpu_percent(_previous_cpu[1], ticks)
    else:
        # On the first read, sample before scanning processes or invoking systemctl.
        time.sleep(.25)
        end = cpu_ticks()
        percent = cpu_percent(ticks, end)
        now, ticks = time.monotonic(), end
    _previous_cpu = now, ticks
    return percent


def service_states():
    units = {"ssh.service": "SSH", "birdnet-usb.service": "USB connection", "systemd-journald.service": "System journal"}
    result = dict.fromkeys(units.values(), "Unknown")
    try:
        cmd = subprocess.run(["systemctl", "show", "--property=Id,LoadState,ActiveState", *units],
                             capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return result
    for block in cmd.stdout.strip().split("\n\n"):
        unit = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if unit.get("Id") in units:
            result[units[unit["Id"]]] = ("Not installed" if unit.get("LoadState") == "not-found"
                                         else unit.get("ActiveState", "unknown").capitalize())
    return result


def workload_state(pid):
    for line in contents(pid / "cgroup").splitlines():
        if line.startswith("0::/"):
            events = contents(CGROUP / line[4:] / "cgroup.events")
            if "frozen 1" in events.splitlines():
                return "Paused"
    fields = contents(pid / "status").splitlines()
    state = next((v.split()[1] for v in fields if v.startswith("State:")), "")
    if state in ("T", "t"):
        return "Paused"
    return "Running" if state and state not in ("Z", "X") else None


def last_phase(directory):
    # The telemetry file grows throughout a run. Only its last complete row is needed.
    try:
        with (directory / "telemetry.csv").open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - 2048))
            lines = f.read().split(b"\n")[:-1]
        phase = lines[-1].split(b",")[1].decode()
    except (OSError, IndexError, UnicodeError):
        return None, None
    match = re.fullmatch(r"(replay|live)-(\d+(?:\.\d+)?)", phase)
    return (match[1], float(match[2])) if match else (None, None)


def run_details(pid, args):
    if "--out" not in args or args[-1] == "--out":
        return {}
    directory = pid / "cwd" / args[args.index("--out") + 1]
    try:
        manifest = json.loads(contents(directory / "run.json"))
    except ValueError:
        manifest = {}
    phase, overlap = last_phase(directory)
    return {"phase": phase, "overlap_s": overlap, **{key: manifest.get(key) for key in
            ("threshold", "window_s", "threads", "thermal_target_c")}}


def workloads():
    runs = []
    detector = "Idle"
    for pid in PROC.glob("[0-9]*"):
        name = contents(pid / "comm")
        if name != "birdnet-go" and not name.startswith("python"):
            continue
        args = contents(pid / "cmdline").split("\0")
        if name == "birdnet-go" and any(s in args for s in ("serve", "realtime")):
            status = workload_state(pid)
            if status and detector != "Running":
                detector = status
        elif any(Path(a).name in ("remaining_thermal.py", "hour_benchmark.py") for a in args[1:3]):
            status = workload_state(pid)
            if status:
                runs.append({"state": status, **run_details(pid, args)})
        elif any(Path(a).name == "station.py" for a in args[1:3]):
            phase = next((a for a in args[2:4] if a in ("live","replay")), None)
            status = workload_state(pid)
            if phase and status:
                runs.append({"state":status,"phase":phase})
    return detector, runs


def recorder_services(detector):
    services = {"Recorder process": detector}
    audio_url = os.getenv("BIRD_ATLAS_AUDIO_HEALTH_URL")
    if audio_url:
        try:
            with urlopen(audio_url, timeout=1) as response:
                sources = json.load(response)["sources"]
            healthy = sum(source.get("state") == "HEALTHY" for source in sources)
            services["Audio watchdog"] = f"{healthy} of {len(sources)} sources healthy" if sources else "No sources"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            services["Audio watchdog"] = "Unavailable"
    database = os.getenv("BIRD_ATLAS_DATABASE")
    if database:
        try:
            uri = Path(database).expanduser().resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=.5)) as conn:
                latest, = conn.execute("SELECT max(detected_at) FROM detections").fetchone()
            services["Last stored detection"] = (datetime.fromtimestamp(latest).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
                                                  if latest is not None else "No detections yet")
        except (sqlite3.Error, OSError, OverflowError, TypeError, ValueError):
            services["Last stored detection"] = "Database unavailable"
    return services


def snapshot(profile):
    cpu = board_cpu()
    mem = {row[0].rstrip(":"): int(row[1]) for row in map(str.split, contents(PROC / "meminfo").splitlines())
           if len(row) >= 2 and row[1].isdigit()}
    temp = number(contents(Path("/sys/class/thermal/thermal_zone0/temp")))
    uptime = number(contents(PROC / "uptime").partition(" ")[0])
    disk = shutil.disk_usage("/")
    recorder_health = os.getenv("BIRD_ATLAS_RECORDER_HEALTH")
    if recorder_health:
        try:
            with urlopen(recorder_health, timeout=1) as response:
                healthy = json.load(response).get("status") == "healthy"
            detector = "Running" if healthy else "Starting"
        except (OSError, ValueError):
            detector = "Unavailable"
        runs, services = [], recorder_services(detector)
    else:
        detector, runs = workloads()
        services = service_states()
    return {"model": contents(PROC / "device-tree/model") or os.getenv("BIRD_ATLAS_STATION_NAME", "Bird Atlas station"), "uptime_s": uptime,
            "cpu_percent": cpu, "temperature_c": None if temp is None else temp / 1000,
            "mem_available_kib": mem.get("MemAvailable"), "mem_total_kib": mem.get("MemTotal"),
            "disk_free_bytes": disk.free, "disk_total_bytes": disk.total,
            "detector": detector, "runs": runs, "services": services,
            "saved": {"window_s":profile["window_s"],"overlap_s":profile["overlap_s"],"threshold":profile["threshold"],
                      "override_count":len(profile["species_thresholds"])}}
