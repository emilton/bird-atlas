#!/usr/bin/env python3
"""Run the microphone-free BirdNET-Go station acceptance tests."""
import argparse
import detector_settings
import csv
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "internal/classifier/data"
LABELS = DATA / "labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt"


def read_json(path):
    return json.loads(path.read_text())


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def verify():
    manifest = ROOT / "SHA256SUMS"
    if not manifest.exists():
        raise ValueError("Run station.py in the extracted test kit")
    for line in manifest.read_text().splitlines():
        expected, name = line.split("  ", 1)
        if digest(ROOT / name) != expected:
            raise ValueError(f"Kit file failed its integrity check: {name}")
    build = read_json(ROOT / "build.json")
    host = platform.system().lower() + "-" + {"aarch64": "arm64"}.get(platform.machine(), platform.machine())
    if host != build["target"] or sys.maxsize <= 2**32:
        raise ValueError(f"This kit is for {build['target']}; this userland reports {host} ({sys.maxsize.bit_length()+1}-bit)")
    return build


def metadata(build, args):
    board = Path("/proc/device-tree/model")
    osrel = Path("/etc/os-release")
    boot = Path("/proc/sys/kernel/random/boot_id")
    return dict(started_utc=datetime.now(timezone.utc).isoformat(), build=build,
                requested_seconds=getattr(args, "seconds", None), pause_at_s=getattr(args, "pause_at", None),
                pause_for_s=getattr(args, "pause_for", None),
                boot_id=boot.read_text().strip() if boot.exists() else None,
                workload=args.command, kernel=platform.release(), os=platform.system(),
                os_release=osrel.read_text() if osrel.exists() else platform.platform(),
                board=board.read_bytes().rstrip(b"\0").decode() if board.exists() else platform.machine(),
                threads=args.threads, overlap_s=args.overlap, threshold=args.threshold,
                species_thresholds=args.species_thresholds, fixture_manifest_sha256=digest(ROOT / "fixtures/manifest.json"))


def ort_path():
    return next(p for p in (ROOT / "lib").iterdir() if p.name.startswith("libonnxruntime.") and not p.is_symlink())


def environment(work):
    # Keep per-user paths, optional network lookups and application files isolated.
    private = work / "home"
    private.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("BIRDNET", "XDG_", "STATION_"))}
    proxy = "http://127.0.0.1:9"
    env.update(HOME=str(private), XDG_CONFIG_HOME=str(private / "config"), XDG_CACHE_HOME=str(private / "cache"),
               XDG_DATA_HOME=str(private / "data"), XDG_STATE_HOME=str(private / "state"),
               HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy,
               no_proxy="127.0.0.1,localhost", NO_PROXY="127.0.0.1,localhost",
               BIRDNET_IMAGE_PACKS_ONLY="true", STATION_REPO=str(ROOT), STATION_ORT=str(ort_path()))
    return env


def replay(args, work, entries):
    env = environment(work)
    all_ok = True
    with (work / "summary.csv").open("x", newline="") as handle:
        writer = None
        for entry in entries:
            name = entry["id"]
            print(f"Replaying {name}", flush=True)
            raw = work / (name + ".json")
            with tempfile.TemporaryDirectory(dir=work) as tmp, (work / (name + ".log")).open("w") as log:
                run = subprocess.run([ROOT / "bin/replay.test", "-test.v", "-test.run=^TestStationReplay$",
                                      "-test.timeout=15m", "-test.count=1"], cwd=tmp,
                                     env=dict(env, TMPDIR=tmp, STATION_FIXTURE=str(ROOT / "fixtures" / entry["file"]),
                                              STATION_THRESHOLD=str(args.threshold), STATION_SPECIES_THRESHOLDS=json.dumps(args.species_thresholds),
                                              STATION_METRICS=str(raw), STATION_OVERLAP=str(args.overlap), STATION_THREADS=str(args.threads)),
                                     stdout=log, stderr=subprocess.STDOUT)
            data = read_json(raw) if run.returncode == 0 and raw.exists() else {}
            hits = data.get("hits", [])
            correct = sum(h["species"] == entry["expected"] for h in hits)
            if not data:
                verdict = "engine_error"
            elif entry["kind"] == "call":
                verdict = "matched" if correct else "missed"
            elif entry["kind"] == "silence":
                verdict = "unexpected_hit" if hits else "quiet"
            else:
                observed = [[h["start_s"], h["species"]] for h in hits]
                if args.overlap == 1.5 and args.threshold == 0.70 and not args.species_thresholds:
                    verdict = "reference_match" if observed == entry["reference_hits"] else "reference_changed"
                else:
                    verdict = "alternate_profile"
            all_ok &= verdict in ("matched", "quiet", "reference_match", "alternate_profile")
            row = dict(fixture=name, kind=entry["kind"], expected_species=entry["expected"] or "",
                       verdict=verdict, threads=args.threads, seconds=entry["seconds"],
                       windows=data.get("windows"), accepted_windows=len(hits) if data else None,
                       matching_windows=correct if data else None, stored_hits=data.get("stored_replay_hits"),
                       inference_p95_ms=data.get("inference", {}).get("p95_ms"),
                       recent_p95_ms=data.get("recent_during_replay", {}).get("p95_ms"),
                       clip_seek_p95_ms=data.get("seek_during_replay", {}).get("p95_ms"),
                       peak_rss_mib=data.get("peak_process_rss_mib"))
            if writer is None:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
            handle.flush()
            print(f"  {verdict} ({len(hits)} windows above threshold)", flush=True)
    return all_ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="verify all inputs and check station prerequisites")
    for name in ("replay", "live"):
        p = sub.add_parser(name)
        p.add_argument("--threads", type=int, choices=[2, 3], default=3)
        p.add_argument("--overlap", type=detector_settings.overlap_value, help="seconds shared by consecutive three-second windows (default: saved station profile)")
        p.add_argument("--out", type=Path, help="new output directory; default is a fresh results/ subdirectory")
        if name == "live":
            p.add_argument("--seconds", type=int, default=180, help="wall-clock duration, minimum 45 seconds")
            p.add_argument("--pause-at", type=int, help="stop the daemon this many seconds into the run")
            p.add_argument("--pause-for", type=int, help="seconds to leave the daemon stopped before restarting")
    args = parser.parse_args()
    build = verify()
    if args.command == "check":
        ctypes.CDLL(str(ort_path()))
        print(f"Verified kit files for {build['target']}, BirdNET-Go {build['source']['commit'][:12]}.")
        print("FFmpeg for live playback:", shutil.which("ffmpeg") or "missing (install the ffmpeg OS package)")
        print("Free space (MiB):", shutil.disk_usage(ROOT).free // 2**20)
        if sys.platform == "linux":
            from pi_baseline import systemd_state
            print("Boot target:", systemd_state("get-default"), "| Display manager:", systemd_state("is-active", "display-manager"))
            print("Hardware watchdog service:", systemd_state("is-active", "watchdog"))
        return 0
    profile = detector_settings.read()
    args.threshold = profile["threshold"]
    args.species_thresholds = profile["species_thresholds"]
    if args.overlap is None:
        args.overlap = profile["overlap_s"]
    if args.command == "live" and (args.seconds < 45 or shutil.which("ffmpeg") is None):
        raise ValueError("Live mode requires ffmpeg on PATH and at least 45 seconds")
    if args.command == "live" and (args.pause_at is not None or args.pause_for is not None):
        if (args.pause_at is None or args.pause_for is None or args.pause_at < 60 or args.pause_for < 5
                or args.seconds - args.pause_at - args.pause_for < 90):
            raise ValueError("A maintenance test needs both flags, at least 60s before the pause, a 5s pause, and 90s after")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or (Path.cwd() / "results" / f"{stamp}-{args.command}-{args.threads}t-{uuid.uuid4().hex[:6]}")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"Results: {out}", flush=True)
    save(out / "run.json", metadata(build, args))
    entries = read_json(ROOT / "fixtures/manifest.json")
    if args.command == "live":
        from live import run_live
        ok = run_live(args, out, entries)
    else:
        ok = replay(args, out, entries)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
