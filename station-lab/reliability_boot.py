#!/usr/bin/env python3
"""Observe a bounded reboot drill and resume the isolated fixture on its original database."""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

from reliability import command, foreign_detectors, read, record, sd_fault_messages, snapshot, stop_owned_fixture, units


def clip_inventory(state):
    db = state / "observations.db"
    result = {}
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        check = [v for v, in con.execute("PRAGMA quick_check")]
        if check != ["ok"]:
            raise RuntimeError(f"SQLite quick_check: {check}")
        for ident, name in con.execute("SELECT id,clip_name FROM detections ORDER BY id"):
            if not name:
                raise ValueError(f"Detection {ident} has no committed clip")
            path = state / "clips" / name
            result[str(ident)] = [name, hashlib.sha256(path.read_bytes()).hexdigest()]
    return result


def fixture(args, state):
    sys.path.insert(0, str(args.kit.resolve()))
    import detector_settings
    import live
    import station
    profile = detector_settings.read()
    class DeadlineOptions(SimpleNamespace):
        # A Zero without an RTC may correct its wall clock after the recorder has started.
        # live.py measures elapsed duration on the monotonic clock.
        @property
        def seconds(self):
            return round(time.monotonic() - self.origin + args.until - time.time())
    options = DeadlineOptions(threads=3, overlap=profile["overlap_s"], threshold=profile["threshold"],
                              species_thresholds=profile["species_thresholds"], origin=time.monotonic(),
                              pause_at=None, pause_for=None)
    original_config = live.config
    def capture_port(work, port, *rest, **kwargs):
        result = original_config(work, port, *rest, **kwargs)
        (args.out / read("/proc/sys/kernel/random/boot_id") / "api-port").write_text(str(port))
        return result
    live.config = capture_port
    entries = station.read_json(station.ROOT / "fixtures/manifest.json")
    return 0 if live.run_live(options, state, entries) else 1


def archive(state, segment):
    for name in ("daemon.log", "lifecycle.csv", "live-summary.json", "host.csv", "observations.csv"):
        if (state / name).exists():
            shutil.copy2(state / name, segment / name)


def start_display(args, state, port, frame, log):
    labels = args.kit / "internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt"
    env = dict(os.environ, BIRD_ATLAS_SCREEN_FILE=str(frame), OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    return subprocess.Popen(["nice", "-n", "10", "/opt/birdnet-oled/venv/bin/python", args.display,
                             "--driver", "virtual", "--database", state / "observations.db",
                             "--build", args.kit / "build.json", "--labels", labels,
                             "--audio-health-url", f"http://127.0.0.1:{port}/api/v2/health/audio"],
                            env=env, stdout=log, stderr=log)


def frame_info(frame):
    try:
        with frame.open("rb") as f:
            stat = os.fstat(f.fileno())
            pixels = f.read()
    except FileNotFoundError:
        return {"state": "absent"}
    age = round(time.time()-stat.st_mtime, 2)
    if not pixels:
        return {"state": "asleep", "age_s": age}
    valid = pixels.startswith(b"\x89PNG\r\n\x1a\n") and len(pixels) >= 24 and struct.unpack(">II", pixels[16:24]) == (32, 128)
    return {"state": "awake" if valid else "invalid", "age_s": age,
            "sha256": hashlib.sha256(pixels).hexdigest()}


def run(args, state):
    if args.until - time.time() < 45:
        return 0
    lock = (Path.home() / ".bird-atlas-reliability.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if command("pgrep", "-x", "birdnet-go") or command("pgrep", "-x", "replay.test"):
        raise RuntimeError("Another recorder or replay is active.")
    args.out.mkdir(parents=True, exist_ok=True)
    state.mkdir(exist_ok=True)
    boot = read("/proc/sys/kernel/random/boot_id")
    segment = args.out / boot
    segment.mkdir()
    plan = args.out.with_name(args.out.name + "-reboots.json")
    abrupt = plan.is_file() and json.loads(plan.read_text()).get("fault_mode") == "kill-fixture-then-reboot"
    check_storage = abrupt or args.check_storage
    if check_storage:
        from recorder_lifecycle import transition
        storage = state / "observations.db"
        receipt = transition("prepare", storage, boot)
        (segment / "storage-start.json").write_text(json.dumps(receipt) + "\n")
    previous = args.out / "last-boot"
    high_id_at_start = 0
    if previous.is_file():
        archive(state, args.out / previous.read_text().strip())
        db = state / "observations.db"
        if db.is_file():
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
                high_id_at_start = con.execute("SELECT coalesce(max(id),0) FROM detections").fetchone()[0]
    previous.write_text(boot)
    selected = [arg for unit in units() for arg in ("-u", unit)]
    frame = Path("/dev/shm") / f"bird-atlas-bench-{os.getuid()}" / "screen"
    journal_args = ["journalctl", "--no-pager", "-b", "-f", "-o", "short-iso-precise", "--no-tail"]
    with (segment / "services.journal").open("x") as service_log, (segment / "kernel.journal").open("x") as kernel_log, (segment / "runner.log").open("x") as log, (segment / "station.jsonl").open("x") as samples:
        service = subprocess.Popen([*journal_args, *selected], stdout=service_log, stderr=service_log)
        kernel = subprocess.Popen([*journal_args, "-k"], stdout=kernel_log, stderr=kernel_log)
        display = None
        web_attached = False
        conflict = False
        next_storage_check = 0
        try:
            worker = subprocess.Popen([sys.executable, __file__, "worker", "--out", args.out,
                                       "--kit", args.kit, "--until", str(args.until)], stdout=log, stderr=log)
            while worker.poll() is None:
                if others := foreign_detectors(worker.pid):
                    record(samples, event="concurrent_detector", other=others)
                    conflict = True
                    stop_owned_fixture(worker, state)
                    break
                if args.display and display is None and (segment / "api-port").is_file():
                    port = int((segment / "api-port").read_text())
                    display = start_display(args, state, port, frame, log)
                if args.web_window and not web_attached and (segment / "api-port").is_file():
                    subprocess.run([sys.executable, args.web_window, "attach", (segment / "api-port").read_text()], check=True)
                    web_attached = True
                telemetry = snapshot()
                record(samples, display=frame_info(frame) if args.display else None, **telemetry)
                if check_storage and time.monotonic() >= next_storage_check:
                    next_storage_check = time.monotonic() + 30
                    kernel_text = command("journalctl", "-b", "-k", "-q", "--no-pager")
                    faults = sd_fault_messages(kernel_text or "")
                    if telemetry["root_readonly"] or str(telemetry["ext4_errors"]) not in ("", "0") or faults:
                        record(samples, event="storage_fault", kernel=faults[-20:],
                               root_readonly=telemetry["root_readonly"], ext4_errors=telemetry["ext4_errors"])
                        try:
                            (args.out / "reboot-injections-stopped.txt").write_text("SD-card fault detected; capture and reset injection stopped.\n")
                        except OSError:
                            pass
                        conflict = True
                        stop_owned_fixture(worker, state)
                        break
                time.sleep(5)
        finally:
            if display is not None:
                display.send_signal(signal.SIGINT)
                try:
                    display.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    display.kill()
                    display.wait()
                frame.unlink(missing_ok=True)
                if frame.parent.exists():
                    frame.parent.rmdir()
            for log_proc in (service, kernel):
                log_proc.terminate()
                log_proc.wait()
    archive(state, segment)
    if check_storage and not conflict and worker.returncode == 0:
        transition("stopped", storage, boot)
    checkpoint = args.out / "checkpoint.json"
    if checkpoint.exists():
        before = json.loads(checkpoint.read_text())
        after = clip_inventory(state)
        saved = before["clips"]
        result = dict(boot_before=before["boot"], boot_after=boot, original_clips=len(saved),
                      all_preserved=all(after.get(k) == v for k, v in saved.items()),
                      new_ids=sorted(int(k) for k in after if int(k) > high_id_at_start),
                      high_id_at_start=high_id_at_start, sqlite_quick_check="ok",
                      fixture=json.loads((state / "live-summary.json").read_text()))
        (segment / "persistence.json").write_text(json.dumps(result, indent=2) + "\n")
    if args.measure_from:
        from reliability_soak import summarize
        manifest = json.loads((args.kit / "fixtures/manifest.json").read_text())
        expected = {r["expected"] for r in manifest if r["kind"] == "call"}
        summary = summarize(args.out, args.measure_from, args.until, expected, args.allow_network_changes)
        (args.out / "overnight-review.json").write_text(json.dumps(summary, indent=2) + "\n")
        if not summary["station_checks_passed"]:
            return 1
    return 1 if conflict else worker.returncode


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "worker", "checkpoint"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, default=Path.home() / "birdnet-pi-test")
    parser.add_argument("--until", type=int)
    parser.add_argument("--measure-from", type=int, help="start of the overnight review window")
    parser.add_argument("--allow-network-changes", action="store_true",
                        help="Keep local recording and external Wi-Fi results separate")
    parser.add_argument("--check-storage", action="store_true", help="Use the field recorder storage checks")
    parser.add_argument("--display", type=Path, help="virtual OLED station.py from the display bundle")
    parser.add_argument("--web-window", type=Path, help="dated bench helper that attaches the temporary local web data source")
    args = parser.parse_args()
    args.out = args.out.resolve()
    state = args.out / "state"
    if args.action == "checkpoint":
        prior = clip_inventory(state)
        if not prior:
            sys.exit("No committed clip to checkpoint.")
        with (args.out / "checkpoint.json").open("x") as dest:
            json.dump(dict(boot=read("/proc/sys/kernel/random/boot_id"), clips=prior), dest)
            dest.flush()
            os.fsync(dest.fileno())
        print(f"Checkpointed {len(prior)} clips.")
    else:
        if args.until is None:
            parser.error("--until is required for run and worker")
        sys.exit(run(args, state) if args.action == "run" else fixture(args, state))
