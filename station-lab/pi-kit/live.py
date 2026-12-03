"""Feed the real daemon a loopback-only WAV stream at microphone speed."""
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import wave
from contextlib import closing
from datetime import datetime, timezone

from detector_settings import DEFAULT, DEFAULT_THRESHOLD
from station import DATA, LABELS, ROOT, environment, ort_path, save
from retention import GRACE, INTERVAL, expire_calls


class Feed(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/calls.wav":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.end_headers()
        size = 0x7fff0000
        header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", size + 36, b"WAVE", b"fmt ", 16,
                             1, 1, 48000, 96000, 2, 16, b"data", size)
        stop = self.server.stop
        self.server.connections += 1
        self.connection.settimeout(3)
        try:
            self.wfile.write(header)
            deadline = time.monotonic()
            with self.server.clock_lock:
                if self.server.origin is None:
                    self.server.origin = deadline
                offset = int((deadline - self.server.origin) * 48000) % self.server.cycle_frames
            while not stop.is_set():
                for entry in self.server.entries:
                    with wave.open(str(ROOT / "fixtures" / entry["file"]), "rb") as wav:
                        if offset >= wav.getnframes():
                            offset -= wav.getnframes()
                            continue
                        wav.setpos(offset)
                        offset = 0
                        while not stop.is_set():
                            chunk = wav.readframes(12000)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            self.server.bytes_sent += len(chunk)
                            deadline += len(chunk) / 96000
                            stop.wait(max(0, deadline - time.monotonic()))
                    if stop.is_set():
                        return
        except (ConnectionError, OSError):
            return


def config(work, port, feedport, threads, overlap=DEFAULT, threshold=DEFAULT_THRESHOLD, species_thresholds=None):
    return {
        "main": {"name": "Pi fixture bench"},
        "birdnet": {"modelpath": str(DATA / "BirdNET_INT8_ARM.onnx"), "labelpath": str(LABELS),
                    "onnxruntimepath": str(ort_path()), "backend": "onnx", "threads": threads,
                    "threshold": threshold, "overlap": overlap, "sensitivity": 1, "locale": "en-us",
                    "rangefilter": {"modelpath": str(DATA / "BirdNET_MData_V2.onnx")}},
        "models": {"enabled": ["birdnet"]},
        "realtime": {"audio": {"source": "", "sources": [],
                               "export": {"path": str(work / "clips"), "enabled": True, "type": "wav",
                                          "retention": {"policy": "none"}}},
                     "rtsp": {"streams": [{"name": "Fixture feed", "enabled": True, "type": "http",
                                           "url": f"http://127.0.0.1:{feedport}/calls.wav"}]},
                     "species": {"config": {name.lower(): {"threshold": cutoff} for name, cutoff in (species_thresholds or {}).items()}},
                     "dynamicthreshold": {"enabled": False}, "falsepositivefilter": {"level": 0},
                     "daylightfilter": {"enabled": False}, "weather": {"provider": "none"},
                     "dashboard": {"thumbnails": {"summary": False, "recent": False}}},
        "webserver": {"port": str(port)}, "sentry": {"enabled": False},
        "output": {"sqlite": {"enabled": True, "path": str(work / "observations.db")}}
    }


def observations(work, export=True):
    db = work / "observations.db"
    columns = ("id", "scientific_name", "detected_at", "confidence", "clip_name", "valid_wav", "clip_seconds")
    rows = []
    if db.is_file():
        # A stopped WAL database may need SQLite to recreate its sidecars on opening.
        with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as con:
            con.execute("PRAGMA query_only=ON")
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='detections'").fetchone():
                for row in con.execute("SELECT d.id,l.scientific_name,d.detected_at,d.confidence,d.clip_name "
                                       "FROM detections d JOIN labels l ON l.id=d.label_id ORDER BY d.id"):
                    valid = False
                    seconds = None
                    if row[4]:
                        try:
                            with wave.open(str(work / "clips" / row[4]), "rb") as clip:
                                if (clip.getframerate() == 48000 and clip.getnchannels() == 1
                                        and clip.getsampwidth() == 2 and clip.getnframes() > 0):
                                    clip.setpos(clip.getnframes() - 1)
                                    valid = len(clip.readframes(1)) == 2
                                    seconds = clip.getnframes() / 48000
                        except (OSError, EOFError, wave.Error):
                            pass
                    rows.append((*row, valid, seconds))
    if export:
        with (work / "observations.csv").open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(columns)
            writer.writerows(rows)
    return rows


def sample(pid, started):
    row = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "elapsed_s": round(time.monotonic() - started, 3), "daemon_rss_mib": None,
           "mem_available_mib": None, "swap_used_mib": None, "swap_in_pages_total": None,
           "swap_out_pages_total": None, "soc_temp_c": None, "daemon_cpu_seconds": None,
           "daemon_write_bytes_total": None}
    if sys.platform == "linux":
        from pi_baseline import sample as system_sample
        row.update(system_sample(Path("/proc")))
        try:
            if pid is None:
                raise FileNotFoundError
            status = Path(f"/proc/{pid}/status").read_text().splitlines()
            rss = next((line for line in status if line.startswith("VmRSS:")), None)
            if rss:
                row["daemon_rss_mib"] = round(int(rss.split()[1])/1024, 2)
            stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            row["daemon_cpu_seconds"] = round((int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK"), 3)
            io = Path(f"/proc/{pid}/io").read_text().splitlines()
            row["daemon_write_bytes_total"] = int(next(line.split()[1] for line in io if line.startswith("write_bytes:")))
        except FileNotFoundError:
            pass
        thermal = Path("/sys/class/thermal/thermal_zone0/temp")
        if thermal.is_file():
            row["soc_temp_c"] = int(thermal.read_text()) / 1000
    elif pid is not None:
        proc = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
        if proc.stdout.strip().isdigit():
            row["daemon_rss_mib"] = round(int(proc.stdout) / 1024, 2)
    return row


def stop_daemon(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    return proc.returncode


def run_live(args, work, entries):
    if sys.platform == "linux":
        import fcntl
        with (Path.home() / ".bird-atlas-detector.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another station recorder holds the detector lock.") from None
            return _run_live(args, work, entries)
    return _run_live(args, work, entries)


def _run_live(args, work, entries):
    env = environment(work)
    with ThreadingHTTPServer(("127.0.0.1", 0), Feed) as server:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            api_port = s.getsockname()[1]
        server.entries = [entry for entry in entries if entry["kind"] != "mixed"]
        server.clock_lock = threading.Lock()
        server.origin = None
        server.cycle_frames = sum(e["seconds"] * 48000 for e in server.entries)
        server.stop = threading.Event()
        server.bytes_sent = server.connections = 0
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        cfg = work / "config.yaml"
        save(cfg, config(work, api_port, server.server_port, args.threads, args.overlap,
                         getattr(args, "threshold", 0.70), getattr(args, "species_thresholds", {})))
        args_list = [*getattr(args, "daemon_prefix", ()), ROOT / "bin/birdnet-go", "--config", cfg, "serve"]
        started = time.monotonic()
        start_epoch = time.time()
        before_pause = {}
        restart_epoch = resume_at = None
        stopped_cleanly = True
        low_space = False
        reached_duration = False
        with (work / "daemon.log").open("w") as log, (work / "host.csv").open("w", newline="") as host, (work / "lifecycle.csv").open("w", newline="") as lifecycle:
            events = csv.writer(lifecycle)
            events.writerow(["elapsed_s", "event", "daemon_pid"])
            def event(name, pid):
                events.writerow([round(time.monotonic() - started, 3), name, pid])
                lifecycle.flush()
            def launch():
                p = subprocess.Popen(args_list, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                event("start" if resume_at is None else "resume", p.pid)
                return p
            proc = launch()
            writer = None
            next_cleanup = INTERVAL
            try:
                while proc is None or proc.poll() is None:
                    elapsed = time.monotonic() - started
                    if elapsed >= next_cleanup and (work / "clips").is_dir() and (work / "observations.db").is_file():
                        expired = expire_calls(work / "observations.db", work / "clips")
                        if expired:
                            event(f"expired_{expired}_clips", proc.pid if proc else "")
                        next_cleanup = elapsed + INTERVAL
                    if args.pause_at is not None and resume_at is None and elapsed >= args.pause_at:
                        stopped_cleanly = stop_daemon(proc) == 0
                        event("maintenance_start", proc.pid)
                        proc = None
                        before_pause = {r[0]:r[4] for r in observations(work, export=False) if r[5]}
                        resume_at = time.monotonic() + args.pause_for
                    elif proc is None and time.monotonic() >= resume_at:
                        restart_epoch = time.time()
                        proc = launch()
                    row = sample(proc.pid if proc else None, started)
                    row["phase"] = "maintenance" if proc is None else ("resumed" if restart_epoch else "monitoring")
                    row["feed_pcm_bytes"] = server.bytes_sent
                    row["feed_connections"] = server.connections
                    row["disk_free_mib"] = shutil.disk_usage(work).free // (1024 * 1024)
                    if writer is None:
                        writer = csv.DictWriter(host, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    host.flush()
                    if row["disk_free_mib"] < 128:
                        low_space = True
                        event("low_disk_space", proc.pid if proc else "")
                        break
                    remaining = args.seconds - (time.monotonic() - started)
                    if remaining <= 0:
                        reached_duration = proc is not None and proc.poll() is None
                        break
                    delay = min(5, remaining)
                    if proc is None:
                        delay = min(delay, max(0, resume_at - time.monotonic()))
                    time.sleep(delay)
            finally:
                capture_ended = time.time()
                try:
                    code = stop_daemon(proc) if proc is not None else None
                    event("stop", proc.pid if proc else "")
                finally:
                    server.stop.set()
                    server.shutdown()
                    server_thread.join()
    rows = observations(work)
    expected = {e["expected"] for e in entries if e["kind"] == "call"}
    matches = sorted({r[1] for r in rows if r[1] in expected and r[5]})
    final_clips = {r[0]: r[4] for r in rows if r[5]}
    cutoff = int(time.time()) - GRACE
    expired_ids = {r[0] for r in rows if r[4] is None and r[2] <= cutoff}
    preserved = all(final_clips.get(ident) == clip or ident in expired_ids for ident, clip in before_pause.items())
    resumed = [r for r in rows if restart_epoch and r[0] not in before_pause and r[2] >= int(restart_epoch) and r[1] in expected and r[5]]
    last = max((r[2] for r in rows if r[5] and r[1] in expected), default=None)
    age = max(0, round(capture_ended - last)) if last else None
    result = dict(requested_seconds=args.seconds, reached_duration=reached_duration, exit_code=code,
                  capture_ended_utc=datetime.fromtimestamp(capture_ended, timezone.utc).isoformat(),
                  observed_seconds=round(capture_ended - start_epoch),
                  feed_connections=server.connections, feed_pcm_bytes=server.bytes_sent, detections=len(rows),
                  valid_linked_clips=sum(r[5] for r in rows), expected_species_with_clip=matches,
                  outside_fixture_species=sorted({r[1] for r in rows} - expected), low_disk_space=low_space,
                  seconds_since_last_expected_detection=age, maintenance_requested=args.pause_at is not None,
                  saved_before_pause=len(before_pause), prior_clips_preserved=preserved, expected_reports_after_resume=len(resumed))
    ok = bool(reached_duration and stopped_cleanly and code == 0 and matches and all(r[5] or r[0] in expired_ids for r in rows)
              and age is not None and age <= server.cycle_frames / 48000 + 30)
    if args.pause_at is not None:
        ok = bool(ok and before_pause and preserved and resumed)
    result["passed"] = ok
    save(work / "live-summary.json", result)
    print(f"Live test {'passed' if ok else 'failed'}: {len(rows)} detections, {result['valid_linked_clips']} playable linked clips.")
    return ok
