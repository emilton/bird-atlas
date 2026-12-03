#!/usr/bin/env python3
"""Build, run and compare the offline BirdNET-Go station workload."""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
from records import write_csvs
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

LAB = Path(__file__).resolve().parent
CACHE = LAB / ".cache"
RESULTS = LAB / "results"
WATCH_REV = "f43b04ddc0fa3111be1048ca5fb9d2e67405da0c"
WATCH_SHA = "7312a488358485b62ad5624a3e30334f16a63c5912933d72f57a2bcb00446d28"
WATCH_URL = f"https://raw.githubusercontent.com/burfus/birdnetgo-friend/{WATCH_REV}/shelly-smart-plug-auto-restart.js"
GO_VERSION = "1.27.4"
TAGS = "noembed,skipfrontend,notflite"
REPLAY = "internal/api/v2/detections"
INPUTS = {
    "model": "internal/classifier/data/BirdNET_INT8_ARM.onnx",
    "labels": "internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt",
}
CHECKS = {
    "internal/audiocore": [
        "TestLiveness_HealthyWithFrames", "TestLiveness_RecoveryAfterRestart",
        "TestLiveness_EscalationAfterMaxRetries", "TestLiveness_NoRestartDuringSupervisedReconnect",
    ],
    "internal/analysis": [
        "TestKeepUpState_EpisodeStartsOnceRecoversOnceAndStartsAgain",
        "TestRecordResultsQueueDrop_SurfacesOnHealthStore", "TestFreshInstall_RestartDetectsExistingV2",
    ],
    "internal/analysis/processor": [
        "TestFlushPendingDetections_UsesEffectiveBaseOverlap",
        "TestSaveAudioAction_BirdAt48kHzNoResample",
        "TestCompositeAction_RepoPath_MultipleDetections",
    ],
    "internal/api/v2/media": ["TestServeAudioByID_PendingExport", "TestAudioRangeConsistencyAcrossSequentialRequests"],
    "internal/api/v2/species": ["TestSpeciesDictionary_OK", "TestSpeciesDictionary_NotModified"],
}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def output(args, cwd=None):
    return subprocess.check_output(args, cwd=cwd)


def source_info(repo):
    def git(*args):
        return output(["git", *args], cwd=repo)
    rev = git("rev-parse", "HEAD").decode().strip()
    diff = git("diff", "--no-ext-diff", "--binary", "HEAD", "--")
    files = sorted(filter(None, git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")))
    h = hashlib.sha256(diff)
    for name in files:
        path = repo / os.fsdecode(name)
        h.update(b"\0" + name + b"\0")
        h.update((os.readlink(path) if path.is_symlink() else digest(path)).encode())
    return {"commit": rev, "dirty": bool(diff or files), "changes_sha256": h.hexdigest()}


def target():
    arch = {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
    value = f"{sys.platform}-{arch}"
    if value not in ("darwin-arm64", "linux-arm64", "linux-amd64"):
        raise ValueError("Supported hosts are Apple silicon macOS and 64-bit Arm or x86 Linux")
    return value


def runtime_version(repo):
    match = re.search(r"^  ONNXRUNTIME_VERSION: '([^']+)'", (repo / "Taskfile.yml").read_text(), re.M)
    if not match:
        raise ValueError("Could not read the ONNX Runtime version from Taskfile.yml")
    return match.group(1)


def sdk_dir():
    return CACHE / target() / f"go-{GO_VERSION}"


def ort_path(repo):
    library = "libonnxruntime.dylib" if sys.platform == "darwin" else "libonnxruntime.so"
    return CACHE / target() / ("ort-" + runtime_version(repo)) / library


def prepare(repo):
    subprocess.run([LAB / "bootstrap.sh"], env={**os.environ, "BIRDNET_REPO": str(repo)}, check=True)
    cached = CACHE / "watchdog.js"
    if not cached.exists() or digest(cached) != WATCH_SHA:
        tmp = CACHE / "watchdog.download"
        subprocess.run(["curl", "-fsSL", "--retry", "3", WATCH_URL, "-o", tmp], check=True)
        if digest(tmp) != WATCH_SHA:
            raise ValueError("Watchdog download failed checksum verification")
        tmp.replace(cached)


def stamp(repo, revision):
    return {"source": revision, "target": target(), "go": GO_VERSION, "build_tags": TAGS,
            "onnxruntime": runtime_version(repo), "overlay_sha256": digest(LAB / "replay_test.go"),
            "packages": sorted([REPLAY, *CHECKS])}


def build(repo, online, revision):
    go = sdk_dir() / "bin/go"
    if not go.exists() or not ort_path(repo).exists():
        raise ValueError("Run ./lab.py prepare to install the project-local tools and dependencies")
    signature = stamp(repo, revision)
    checks = CACHE / "checks"
    checks.mkdir(exist_ok=True)
    overlay = CACHE / "overlay.json"
    virtual = repo / REPLAY / "station_replay_test.go"
    if virtual.exists():
        raise ValueError(f"Overlay would mask an existing file: {virtual}")
    overlay.write_text(json.dumps({"Replace": {str(virtual): str(LAB / "replay_test.go")}}))
    env = {**os.environ, "GOENV": "off", "GOTOOLCHAIN": "local", "GOWORK": "off", "GOFLAGS": "",
           "GOTELEMETRY": "off", "CGO_ENABLED": "1", "GOPATH": str(CACHE / "gopath"),
           "GOMODCACHE": str(CACHE / "gopath/pkg/mod"), "GOCACHE": str(CACHE / "build"),
           "TMPDIR": str(CACHE / "tmp")}
    if not online:
        env.update(GOPROXY="off", GOSUMDB="off", GOVCS="*:off")
    packages = [REPLAY, *CHECKS]
    print(f"Building {len(packages)} test packages against the selected checkout…", flush=True)
    manifest = checks / "build.json"
    if manifest.exists():
        manifest.unlink()
    subprocess.run([go, "test", "-c", "-p=4", "-mod=readonly", "-tags=" + TAGS, "-ldflags=-s -w",
                    "-overlay", overlay, "-o", checks, *("./" + p for p in packages)],
                   cwd=repo, env=env, check=True)
    if stamp(repo, source_info(repo)) != signature:
        raise ValueError("Source or replay changed while compiling. Build again")
    names = [p.split("/")[-1] + ".test" for p in packages]
    signature["binaries"] = {name: digest(checks / name) for name in names}
    manifest.write_text(json.dumps(signature, indent=2) + "\n")
    return checks


def prepared_checks(repo, revision):
    checks = CACHE / "checks"
    saved = json.loads((checks / "build.json").read_text())
    binaries = saved.pop("binaries")
    if saved != stamp(repo, revision):
        raise ValueError("Prepared binaries do not match this checkout, host target or replay. Rebuild with prepare")
    for pkg in [REPLAY, *CHECKS]:
        name = pkg.split("/")[-1] + ".test"
        if digest(checks / name) != binaries[name]:
            raise ValueError(f"Prepared binary failed verification: {name}")
    return checks


def sandbox(scratch):
    if sys.platform == "darwin":
        profile = ('(version 1)(allow default)(deny network*)(deny file-write*)'
                   '(allow file-write* (literal "/dev/null") (subpath ' + json.dumps(str(scratch)) + '))')
        return ["/usr/bin/sandbox-exec", "-p", profile]
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise ValueError("Install bubblewrap to run the offline workload on Linux")
    return [bwrap, "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/", "--dev", "/dev",
            "--proc", "/proc", "--bind", str(scratch), str(scratch), "--"]


def checked_process(args, env, scratch, log):
    with log.open("w") as stream:
        proc = subprocess.run([*sandbox(scratch), *args], cwd=scratch, env=env,
                              stdout=stream, stderr=subprocess.STDOUT, timeout=240)
    content = log.read_text(errors="replace")
    if proc.returncode:
        raise ValueError(f"Workload failed. Full log: {log}\n" + "\n".join(content.splitlines()[-22:]))
    return content


def test_cases(binary, names, env, scratch, log):
    expression = "^(" + "|".join(names) + ")$"
    content = checked_process([binary, "-test.v", "-test.count=1", "-test.timeout=3m",
                               "-test.run=" + expression], env, scratch, log)
    passed = set(re.findall(r"^--- PASS: (\w+) \(", content, re.M))
    if set(names) != passed:
        raise ValueError(f"Test selection mismatch in {log}: expected {names}, got {sorted(passed)}")


def machine():
    if sys.platform == "darwin":
        cpu = output(["sysctl", "-n", "machdep.cpu.brand_string"]).decode().strip()
        os_release = platform.mac_ver()[0]
    else:
        model = Path("/proc/device-tree/model")
        info = Path("/proc/cpuinfo").read_text(errors="replace")
        names = re.findall(r"^model name\s*:\s*(.+)$", info, re.M)
        cpu = model.read_bytes().rstrip(b"\0").decode() if model.exists() else next(iter(names), platform.machine())
        os_release = platform.release()
    return {"target": target(), "cpu": cpu, "os_release": os_release}


def validate_profiles(args):
    if not 1 <= args.threads <= 64:
        raise ValueError("Use 1 to 64 inference threads")
    if len(set(args.overlap)) != len(args.overlap) or any(not math.isfinite(x) or not 0 <= x <= 2.9 for x in args.overlap):
        raise ValueError("Overlaps must be distinct and between 0 and 2.9 seconds")


def run_workload(repo, args):
    validate_profiles(args)
    fixture = args.fixture.resolve() if args.fixture else repo / "soundscape.wav"
    if not fixture.is_file():
        raise ValueError(f"Missing replay WAV: {fixture}")
    node = shutil.which("node")
    if not node:
        raise ValueError("Install Node.js to run the mocked plug watchdog")
    watchdog = args.watchdog_script.resolve() if args.watchdog_script else CACHE / "watchdog.js"
    if not watchdog.is_file():
        raise ValueError("Missing watchdog script. Run prepare or provide --watchdog-script")
    watch_hash = digest(watchdog)
    if not args.watchdog_script and watch_hash != WATCH_SHA:
        raise ValueError("Run prepare to restore the pinned watchdog")
    revision = source_info(repo)
    checks = prepared_checks(repo, revision) if args.prepared else build(repo, online=False, revision=revision)
    started = dt.datetime.now(dt.timezone.utc)
    dest = RESULTS / (started.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6])
    dest.mkdir(parents=True)
    result = {"format": 2, "run_id": dest.name, "started_utc": started.isoformat(), "host": machine(),
              "source": revision, "go": GO_VERSION, "onnxruntime": runtime_version(repo), "build_tags": TAGS,
              "files_sha256": {k: digest(repo / p) for k, p in INPUTS.items()},
              "lab_sha256": {n: digest(LAB / n) for n in ("replay_test.go", "lab.py", "records.py", "watchdog.cjs")},
              "inference_threads": args.threads, "threshold": 0.70, "window_s": 3, "checks": [], "replays": []}
    result["files_sha256"]["recording"] = digest(fixture)
    with tempfile.TemporaryDirectory(dir=CACHE / "tmp") as tmp:
        scratch = Path(tmp).resolve()
        env = {"PATH": os.defpath, "TMPDIR": tmp, "TZ": "UTC", "LANG": "C", "ORT_DISABLE_TELEMETRY": "1",
               "STATION_REPO": str(repo), "STATION_FIXTURE": str(fixture), "STATION_ORT": str(ort_path(repo)), "STATION_THREADS": str(args.threads)}
        result["isolation"] = "macOS sandbox-exec" if sys.platform == "darwin" else "Linux bubblewrap network namespace"
        for package, names in CHECKS.items():
            pkg = package.split("/")[-1]
            test_cases(checks / (pkg + ".test"), names, env, scratch, dest / (pkg + ".log"))
            result["checks"].extend(names)
        print(f"{len(result['checks'])} upstream station checks passed.", flush=True)
        raw = checked_process([node, LAB / "watchdog.cjs", watchdog], env, scratch, dest / "watchdog.log")
        outcomes = json.loads(raw)
        if watch_hash == WATCH_SHA and outcomes["eight_timeouts"]["relay"] != [
                {"after_probe": 8, "on": False, "toggle_after_s": 10}]:
            raise ValueError("Pinned watchdog behavior differed from its reference")
        result["watchdog"] = {"sha256": watch_hash, "scenarios": outcomes}
        for overlap in args.overlap:
            metrics = scratch / f"replay-{overlap:g}.json"
            local_env = {**env, "STATION_OVERLAP": str(overlap), "STATION_METRICS": str(metrics)}
            test_cases(checks / "detections.test", ["TestStationReplay"], local_env, scratch,
                       dest / f"replay-{overlap:g}.log")
            replay = json.loads(metrics.read_text())
            replay["overlap_s"] = overlap
            result["replays"].append(replay)
            print(f"{overlap:g}s overlap: {replay['windows']} windows, {len(replay['hits'])} hits, "
                  f"recent p95 {replay['recent_during_replay']['p95_ms']:.2f} ms, "
                  f"seek p95 {replay['seek_during_replay']['p95_ms']:.2f} ms.", flush=True)
    if source_info(repo) != revision:
        raise ValueError("The checkout changed during the run. Rerun to capture a consistent result")
    path = dest / "result.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    write_csvs(dest, [("", result)])
    print(path)


def compare(before, after):
    a, b = [json.loads(p.read_text()) for p in (before, after)]
    if any(r["format"] not in (1, 2) for r in (a, b)):
        raise ValueError("Unsupported result format")
    print(f"{a['host']['cpu']} ({a['source']['commit'][:12]}) -> {b['host']['cpu']} ({b['source']['commit'][:12]})")
    for field in ("host", "source", "go", "onnxruntime", "files_sha256", "lab_sha256", "inference_threads", "threshold", "build_tags"):
        if a[field] != b[field]:
            print(f"Changed comparison input: {field}")
    for label in ("seven_timeouts", "eight_timeouts", "intermittent_success"):
        x, y = (r["watchdog"]["scenarios"][label]["relay"] for r in (a, b))
        if x != y:
            print(f"Watchdog {label}: {x} -> {y}")
    if a["watchdog"]["sha256"] != b["watchdog"]["sha256"]:
        print("Changed watchdog script")
    profiles = [{r["overlap_s"]: r for r in row["replays"]} for row in (a, b)]
    common = sorted(profiles[0].keys() & profiles[1].keys(), reverse=True)
    if not common:
        raise ValueError("Results share no overlap profile")
    for profile in sorted(profiles[0].keys() ^ profiles[1].keys()):
        print(f"Only one run included {profile:g}s overlap.")
    for overlap in common:
        x, y = [p[overlap] for p in profiles]
        def hits(r):
            return {(h["start_s"], h["species"]) for h in r["hits"]}
        lost, added = sorted(hits(x) - hits(y)), sorted(hits(y) - hits(x))
        print(f"\n{overlap:g}s overlap, {x['windows']} -> {y['windows']} windows, "
              f"{len(x['hits'])} -> {len(y['hits'])} hits")
        print(f"  Lost {lost}. Added {added}.")
        for field in ("inference", "recent_during_replay", "seek_during_replay"):
            print(f"  {field} p95 ms: {x[field]['p95_ms']:.2f} -> {y[field]['p95_ms']:.2f}")
        print(f"  Peak process RSS MiB: {x['peak_process_rss_mib']:.1f} -> {y['peak_process_rss_mib']:.1f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(os.environ.get("BIRDNET_REPO", LAB.parent / "birdnet-go")))
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("prepare", help="download local dependencies and compile the selected test packages")
    run = commands.add_parser("run", help="rebuild from cached dependencies and run in isolation")
    run.add_argument("--prepared", action="store_true", help="verify and use already-built binaries without invoking Go")
    run.add_argument("--fixture", type=Path, help="48 kHz mono 16-bit PCM WAV, at least 15 seconds")
    run.add_argument("--threads", type=int, default=3)
    run.add_argument("--overlap", type=float, nargs="+", default=[1.5, 0.0], metavar="SECONDS")
    run.add_argument("--watchdog-script", type=Path, help="run a local candidate through the same mocked plug")
    diff = commands.add_parser("compare", help="compare two result.json files")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()
    if args.cmd == "compare":
        return compare(args.before, args.after)
    (CACHE / "tmp").mkdir(parents=True, exist_ok=True)
    repo = args.repo.resolve()
    with (CACHE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.cmd == "prepare":
            prepare(repo)
            build(repo, online=True, revision=source_info(repo))
            print("Prepared. Run ./lab.py run to record a result.")
        else:
            run_workload(repo, args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
