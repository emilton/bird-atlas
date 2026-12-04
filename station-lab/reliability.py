#!/usr/bin/env python3
"""Collect station reliability evidence on the Pi or probe it from a wireless client."""
import argparse
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timezone
import fcntl
import getpass
import json
import os
import re
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def record(stream, **values):
    print(json.dumps(dict(utc=utc(), **values)), file=stream, flush=True)


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def command(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=6)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def units():
    account = getpass.getuser()
    return ["NetworkManager.service", "avahi-daemon.service", "wpa_supplicant.service",
            f"bird-atlas-wifi@{account}.service", f"bird-atlas-wlan@{account}.socket",
            f"bird-atlas-wlan@{account}.service", f"bird-atlas-recorder@{account}.service",
            f"bird-atlas-retention@{account}.timer", f"bird-atlas-retention@{account}.service",
            f"birdnet-oled@{account}.service"]


def wifi_mode():
    try:
        return json.loads(read("/run/bird-atlas-wifi/status.json"))["mode"]
    except (ValueError, KeyError):
        return "unknown"


def sd_fault_messages(text):
    """Identify root SD-card failures without treating the Wi-Fi SDIO card as storage."""
    faults = []
    for line in text.splitlines():
        low = line.lower()
        if "does not support reading read-only switch, assuming write-enable" in low:
            continue  # Normal SD host capability message on the Zero 2 W.
        target = any(s in low for s in ("mmcblk0", "mmc0:", "buffer i/o error", "ext4-fs error"))
        failure = re.search(r"error|timed? out|timeout|crc|corrupt|aborted?|read.only|resetting", low)
        if target and failure:
            faults.append(line)
    return faults


def snapshot():
    # Unit name identifies the Python services. comm keeps secrets in process arguments out of logs.
    fields = "Id,ActiveState,SubState,MainPID,NRestarts,ConditionResult"
    services = command("systemctl", "show", "-p", fields, *units())
    processes = command("ps", "-eo", "pid=,ppid=,comm=,pcpu=,rss=", "--sort=-pcpu")
    names = {"birdnet-go", "ffmpeg", "NetworkManager", "dnsmasq", "avahi-daemon",
             "wpa_supplicant", "sha256sum", "python3"}
    proc_lines = (processes or "").splitlines()
    kept = [line.strip() for i, line in enumerate(proc_lines)
            if i < 8 or (len(line.split()) >= 5 and line.split()[2] in names)]
    vm = dict(line.split() for line in read("/proc/vmstat").splitlines())
    mem = dict((line.split()[0][:-1], int(line.split()[1])) for line in read("/proc/meminfo").splitlines())
    cma_free = mem.get("CmaFree")
    zram = read("/sys/block/zram0/mm_stat").split()
    sd = read("/sys/block/mmcblk0/stat").split()
    wireless = next((line.split(":",1)[1].split() for line in read("/proc/net/wireless").splitlines()
                     if line.strip().startswith("wlan0:")), [])
    return dict(sd_sectors_written=int(sd[6]) if len(sd)>6 else None,
                sd_sectors_read=int(sd[2]) if len(sd)>2 else None,
                sd_reads_completed=int(sd[0]) if len(sd)>0 else None,
                sd_writes_completed=int(sd[4]) if len(sd)>4 else None,
                sd_read_time_ms=int(sd[3]) if len(sd)>3 else None,
                sd_write_time_ms=int(sd[7]) if len(sd)>7 else None,
                sd_io_ms=int(sd[9]) if len(sd)>9 else None,
                sd_weighted_io_ms=int(sd[10]) if len(sd)>10 else None,
                wifi_link_quality=float(wireless[1].rstrip(".")) if len(wireless)>2 else None,
                wifi_signal_dbm=float(wireless[2].rstrip(".")) if len(wireless)>2 else None,
                ext4_errors=read("/sys/fs/ext4/mmcblk0p2/errors_count"),
                root_readonly=bool(os.statvfs("/").f_flag & os.ST_RDONLY), boot_id=read("/proc/sys/kernel/random/boot_id"), uptime=read("/proc/uptime").split()[0],
                mode=wifi_mode(), carrier=read("/sys/class/net/wlan0/carrier"),
                wlan_operstate=read("/sys/class/net/wlan0/operstate"),
                wifi_soft_blocks=[read(r / "soft") for r in Path("/sys/class/rfkill").glob("rfkill*")
                                  if read(r / "type") == "wlan"],
                cpu_ticks=read("/proc/stat").splitlines()[0], avail_kib=mem["MemAvailable"],
                free_outside_cma_kib=mem["MemFree"] - cma_free if cma_free is not None else None,
                cma_total_kib=mem.get("CmaTotal"), cma_free_kib=cma_free,
                zram_physical_kib=int(zram[2]) // 1024 if len(zram) > 2 and zram[2].isdigit() else None,
                capture=[read(p).splitlines()[:1] for p in Path("/proc/asound").glob("card*/pcm*c/sub*/status")],
                oom_kill=vm.get("oom_kill"), swap_in=vm.get("pswpin"), swap_out=vm.get("pswpout"),
                temp_mc=read("/sys/class/thermal/thermal_zone0/temp"), throttled=command("vcgencmd", "get_throttled"),
                free_mib=shutil.disk_usage(".").free // 2**20, processes=kept,
                services=(services.split("\n\n") if services else None))


@contextmanager
def live_journal(out):
    # Prior boot journals may be volatile. Keep incident evidence even if round cleanup never runs.
    matches = ["_TRANSPORT=kernel"]
    for unit in units():
        matches.extend(["+", "_SYSTEMD_UNIT=" + unit])
    matches.extend(["+", "_SYSTEMD_USER_UNIT=bird-atlas-settings.service"])
    with (out / "during.journal").open("x") as log:
        follower = subprocess.Popen(["journalctl", "-q", "--no-pager", "-o", "short-iso-precise",
                                     "-n", "0", "-f", *matches], stdout=log, stderr=log)
        try:
            yield
        finally:
            follower.terminate()
            follower.wait()


def journals(out, start, end):
    bounds = ["--since=@" + str(int(start)), "--until=@" + str(int(end) + 1),
              "--no-pager", "--quiet", "-o", "short-iso-precise"]
    selected = [arg for unit in units() for arg in ("-u", unit)]
    queries = {"services": selected, "kernel": ["-k"], "settings": ["--user", "-u", "bird-atlas-settings"]}
    for name, query in queries.items():
        with (out / (name + ".journal")).open("x") as log:
            result = subprocess.run(["journalctl", *bounds, *query], stdout=log, stderr=log)
            if result.returncode:
                print("journalctl exit", result.returncode, file=log)


def foreign_detectors(parent_pid):
    """Only one real model fits on the Zero. An unrelated launcher may race preflight."""
    others = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        raw = read(stat)
        if not raw:
            continue
        head, _, tail = raw.rpartition(")")
        name = head.partition("(")[2]
        if name in {"birdnet-go", "replay.test"} and int(tail.split()[1]) != parent_pid:
            others.append({"pid": int(stat.parent.name), "name": name, "cgroup": read(stat.parent / "cgroup")})
    return others


def stop_owned_fixture(proc, work):
    if proc.poll() is not None:
        return
    events = work / "lifecycle.csv"
    if events.is_file():
        with events.open() as stream:
            starts = [r for r in csv.DictReader(stream) if r.get("event") in ("start", "resume")]
        if starts:
            pid = int(starts[-1]["daemon_pid"])
            status = read(f"/proc/{pid}/stat")
            if status and int(status.rpartition(")")[2].split()[1]) == proc.pid:
                try:
                    os.kill(pid, signal.SIGINT)
                    proc.wait(timeout=25)
                    return
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass
    proc.terminate()
    proc.wait(timeout=15)


def confirmed_clip(work):
    db = work / "observations.db"
    if not db.is_file():
        return False
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.5)) as con:
            paths = con.execute("SELECT clip_name FROM detections WHERE clip_name IS NOT NULL ORDER BY id DESC LIMIT 8")
            return any((work / "clips" / name).is_file() for name, in paths)
    except sqlite3.OperationalError:
        return False


def radio_off(events):
    # Arm the release outside both the SSH session and the test process before removing Wi-Fi.
    profile = command("nmcli", "-g", "GENERAL.CON-UUID", "device", "show", "wlan0")
    if not profile or wifi_mode() != "home":
        raise RuntimeError("The radio round requires a connected home profile.")
    tag = f"atlas-radio-on-{os.getpid()}"
    subprocess.run(["sudo", "-n", "systemd-run", "--quiet", "--collect", "--unit=" + tag,
                    "--on-active=60s", "--timer-property=AccuracySec=1s",
                    "/usr/bin/nmcli", "radio", "wifi", "on"], check=True)
    subprocess.run(["sudo", "-n", "/usr/bin/nmcli", "radio", "wifi", "off"], check=True)
    record(events, event="radio_off", release_unit=tag, release_after_s=60)
    return profile


def monitor(args, fixture):
    if sys.platform != "linux":
        raise SystemExit("Run the observer on the Pi.")
    out = args.out.resolve()
    kit = args.kit.resolve() if fixture else None
    if fixture:
        # Prevent competing fixture rounds, including ones launched by another terminal.
        lock = (Path.home() / ".bird-atlas-reliability.lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if command("pgrep", "-x", "birdnet-go") or command("pgrep", "-x", "replay.test"):
            raise SystemExit("An existing recorder or replay owns this bench. Use observe for field capture.")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    start = time.time()
    workers = []
    conflict = False
    proc = None
    with live_journal(out), (out / "events.jsonl").open("x") as events, (out / "station.jsonl").open("x") as samples, (out / "runner.log").open("x") as log:
        origin = time.monotonic()
        record(events, event="start", seconds=args.seconds, kind=args.kind if fixture else "observe")
        try:
            if fixture:
                proc = subprocess.Popen([sys.executable, kit / "station.py", "live", "--seconds", str(args.seconds),
                                         "--out", out / "fixture"], cwd=kit, stdout=log, stderr=subprocess.STDOUT)
            issued = False
            rescue_profile = None
            rescue_at = None
            next_tick = origin
            while True:
                elapsed = time.monotonic() - origin
                if proc is not None and (others := foreign_detectors(proc.pid)):
                    record(events, event="concurrent_detector", other=others)
                    conflict = True
                    break
                # Start the CPU load relative to detector launch, after kit verification.
                detector_started = fixture and (out / "fixture/lifecycle.csv").is_file()
                if detector_started and not issued and args.kind in ("cpu", "radio"):
                    old_enough = time.time() - (out / "fixture/run.json").stat().st_mtime >= 120
                    if old_enough and confirmed_clip(out / "fixture"):
                        if args.kind == "cpu":
                            for _ in range(2):
                                workers.append(subprocess.Popen(["timeout", "180s", "sha256sum", "/dev/zero"],
                                                                stdout=subprocess.DEVNULL))
                            record(events, event="cpu_start", duration_s=180, workers=[p.pid for p in workers])
                        else:
                            rescue_profile = radio_off(events)
                            rescue_at = time.monotonic() + 155
                        issued = True
                if rescue_profile and time.monotonic() >= rescue_at:
                    if wifi_mode() != "home":
                        record(events, event="rescue_required")
                        subprocess.run(["sudo", "-n", "/usr/bin/nmcli", "--wait", "35", "connection", "up",
                                        "uuid", rescue_profile, "ifname", "wlan0"], check=True)
                    rescue_profile = None
                if workers and all(p.poll() is not None for p in workers):
                    record(events, event="cpu_stop", codes=[p.returncode for p in workers])
                    workers.clear()
                record(samples, elapsed_s=round(elapsed, 2), **snapshot())
                if proc is not None and proc.poll() is not None:
                    break
                if proc is None and elapsed >= args.seconds:
                    break
                next_tick += 5
                time.sleep(max(0, next_tick - time.monotonic()))
        finally:
            if proc is not None and proc.poll() is None:
                stop_owned_fixture(proc, out / "fixture")
            for p in workers:
                if p.poll() is None:
                    p.terminate()
                p.wait()
            record(events, event="end", fixture_exit=proc.poll() if proc else None)
            journals(out, start, time.time())
    return 1 if conflict else (proc.returncode if proc else 0)


def client(args):
    opener = build_opener(ProxyHandler({}))
    url = "http://birdatlas.local/api/wifi"
    if args.start_at:
        while time.time() < args.start_at:
            time.sleep(min(30, args.start_at - time.time()))
    origin = time.monotonic()
    duration = args.seconds if not args.start_at else max(0, args.start_at + args.seconds - time.time())
    with args.out.open("x") as log:
        while True:
            started = time.monotonic()
            if args.start_at and time.time() >= args.start_at + args.seconds:
                break
            try:
                with opener.open(url, timeout=3) as response:
                    mode = json.load(response)["mode"]
                    record(log, status=response.status, mode=mode, url=response.geturl(),
                           latency_ms=round(1000 * (time.monotonic() - started)))
            except (OSError, ValueError, KeyError) as err:
                record(log, error=type(err).__name__, reason=str(err),
                       latency_ms=round(1000 * (time.monotonic() - started)))
            if time.monotonic() >= origin + duration:
                break
            time.sleep(max(0, min(started + 5, origin + duration) - time.monotonic()))
    if args.start_at:
        from reliability_soak import summarize_client
        result = summarize_client(args.out, args.start_at, args.start_at + args.seconds)
        if args.defer_verdict:
            result["requires_reboot_correlation"] = True
        args.out.with_suffix(".summary.json").write_text(json.dumps(result, indent=2) + "\n")
        return 0 if args.defer_verdict or result["client_checks_passed"] else 1
    return 0


def review(args):
    out = args.out.resolve()
    samples = [json.loads(line) for line in (out / "station.jsonl").read_text().splitlines()]
    events = [json.loads(line) for line in (out / "events.jsonl").read_text().splitlines()]
    with (out / "fixture/host.csv").open() as f:
        host = list(csv.DictReader(f))
    with (out / "fixture/observations.csv").open() as f:
        observations = list(csv.DictReader(f))
    live = json.loads((out / "fixture/live-summary.json").read_text())
    if not samples or not events or not host:
        raise SystemExit("Incomplete sample, event or fixture log.")
    elapsed = [float(row["elapsed_s"]) for row in host]
    pcm = [int(row["feed_pcm_bytes"]) for row in host]
    growing = [elapsed[i] for i in range(1, len(host)) if pcm[i] > pcm[i-1]]
    gaps = [b - a for a, b in zip(growing, growing[1:] + elapsed[-1:])]
    counts = {}
    for row in observations:
        if row["valid_wav"] == "True":
            species = row["scientific_name"]
            counts[species] = counts.get(species, 0) + 1
    # This query also works separately on the Pi before shipping the compact logs.
    db = out / "fixture/observations.db"
    integrity = None
    if db.is_file():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
            integrity = [r[0] for r in con.execute("PRAGMA quick_check")]
    throttled = sorted({row["throttled"] for row in samples if row["throttled"]})
    restarts = {}
    for row in samples:
        for block in row.get("services") or []:
            unit = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            if "NRestarts" in unit:
                restarts.setdefault(unit["Id"], []).append(int(unit["NRestarts"]))
    details = dict(fixture=live, duration_s=elapsed[-1], modes=sorted({s["mode"] for s in samples}),
                   boot_ids=sorted({s["boot_id"] for s in samples}), sqlite_quick_check=integrity,
                   clip_counts=counts, first_feed_sample_s=growing[0] if growing else None,
                   longest_feed_sample_gap_s=round(max(gaps), 2) if gaps else None,
                   min_available_mib=round(min(s["avail_kib"] for s in samples)/1024, 1),
                   max_temperature_c=max(int(s["temp_mc"]) for s in samples if s["temp_mc"])/1000,
                   min_free_mib=min(s["free_mib"] for s in samples),
                   oom_delta=int(samples[-1]["oom_kill"])-int(samples[0]["oom_kill"]),
                   swap_in_pages=int(samples[-1]["swap_in"])-int(samples[0]["swap_in"]),
                   swap_out_pages=int(samples[-1]["swap_out"])-int(samples[0]["swap_out"]),
                   restart_counter_changes={k:max(v)-min(v) for k,v in restarts.items() if max(v)!=min(v)},
                   throttle_readings=throttled, events=events)
    # Count audible targets by their capture timestamps, independently of when the row was flushed.
    starts = [e for e in events if e["event"] in ("radio_off", "cpu_start")]
    if starts:
        fault_start = datetime.fromisoformat(starts[0]["utc"]).timestamp()
        stops = [e for e in events if e["event"] == "cpu_stop"]
        fault_end = (datetime.fromisoformat(stops[0]["utc"]).timestamp() if stops else
                     fault_start + starts[0].get("release_after_s", 0))
        expected = set(live["expected_species_with_clip"])
        phases = dict(before=0, during=0, after=0)
        for row in observations:
            if row["valid_wav"] == "True" and row["scientific_name"] in expected:
                detected = int(row["detected_at"])
                phase = "before" if detected < fault_start else "during" if detected < fault_end else "after"
                phases[phase] += 1
        details["expected_playable_by_phase"] = phases
    if args.client_log:
        probes = [json.loads(line) for line in args.client_log.read_text().splitlines()]
        probes = [p for p in probes if events[0]["utc"] <= p["utc"] <= events[-1]["utc"]]
        ok = sorted(p["latency_ms"] for p in probes if p.get("status") == 200)
        details["client"] = dict(attempts=len(probes), success=len(ok), errors=len(probes)-len(ok),
                                 p95_ms=ok[(95*len(ok)-1)//100] if ok else None)
    print(json.dumps(details, indent=2))
    return 0


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("round", "observe", "client"):
        p = sub.add_parser(name)
        p.add_argument("--seconds", type=int, default=600)
        p.add_argument("--out", type=Path, required=True, help="new directory (client: new JSONL file)")
        if name == "client":
            p.add_argument("--defer-verdict", action="store_true",help="score planned outages with the Pi logs after collection")
            p.add_argument("--start-at", type=int, help="UTC epoch of a one-time probe window")
        if name == "round":
            p.add_argument("--kit", type=Path, default=Path.home() / "birdnet-pi-test")
            p.add_argument("--kind", choices=("baseline", "cpu", "radio"), required=True)
    p = sub.add_parser("review", help="summarize a completed fixture round")
    p.add_argument("--out", type=Path, required=True, help="completed round directory")
    p.add_argument("--client-log", type=Path, help="external probe from the same round")
    args = parser.parse_args()
    if args.action == "review":
        return review(args)
    if args.seconds <= 0 or (args.action == "round" and args.seconds < (400 if args.kind in ("cpu", "radio") else 45)):
        parser.error("duration too short for this workload")
    return client(args) if args.action == "client" else monitor(args, args.action == "round")


if __name__ == "__main__":
    sys.exit(main())
