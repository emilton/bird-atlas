#!/usr/bin/env python3
"""Build the backend and the fixture test for a specific OS/architecture."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import lab

def build(repo, dest, target, zig=None, offline=False):
    dest.mkdir(parents=True, exist_ok=True)
    scratch = LAB / ".cache/pi-build"
    scratch.mkdir(parents=True, exist_ok=True)
    system, arch = target.split("-")
    env = dict(os.environ, GOENV="off", GOWORK="off", GOTOOLCHAIN="local", GOTELEMETRY="off",
               GOCACHE=str(LAB / ".cache/build"), GOPATH=str(LAB / ".cache/gopath"),
               GOFLAGS="", CGO_ENABLED="1", GOOS=system, GOARCH=arch)
    if offline:
        env.update(GOPROXY="off", GOSUMDB="off", GOVCS="*:off")
    if zig:
        # Target the glibc baseline of 64-bit Raspberry Pi OS Bookworm.
        env.update(CC=shlex.quote(str(zig)) + " cc -target aarch64-linux-gnu.2.36",
                   CXX=shlex.quote(str(zig)) + " c++ -target aarch64-linux-gnu.2.36",
                   ZIG_GLOBAL_CACHE_DIR=str(scratch / "zig-cache"), ZIG_LOCAL_CACHE_DIR=str(scratch / "zig-local"))
    elif target != lab.target():
        raise ValueError("Build natively or supply --zig for a linux-arm64 cross-build")
    if zig and target != "linux-arm64":
        raise ValueError("The cross-build target is linux-arm64")
    go = lab.sdk_dir() / "bin/go"
    checkout = lab.source_info(repo)
    version = checkout["commit"][:12] + ("-local" if checkout["dirty"] else "")
    flags = ["-p=3", "-mod=readonly", "-tags=" + lab.TAGS, "-ldflags=-s -w -X main.version=" + version]
    config = repo / "internal/api/config.go"
    original = 'cfg.Host = "" // Bind to all interfaces (0.0.0.0)'
    if config.read_text().count(original) != 1:
        raise ValueError("Review the upstream listener definition before building the test kit")
    local_config = scratch / ("config-" + target + ".go")
    local_config.write_text(config.read_text().replace(original, 'cfg.Host = "127.0.0.1"'))
    virtual = repo / lab.REPLAY / "station_replay_test.go"
    if virtual.exists():
        raise ValueError(f"Replay overlay conflicts with {virtual}")
    overlay = scratch / ("overlay-" + target + ".json")
    hour_virtual = repo / lab.REPLAY / "station_hour_sweep_test.go"
    if hour_virtual.exists():
        raise ValueError(f"Hour benchmark overlay conflicts with {hour_virtual}")
    overlay.write_text(json.dumps({"Replace": {str(virtual): str(LAB / "replay_test.go"),
                        str(hour_virtual): str(LAB / "hour_sweep_test.go"), str(config): str(local_config)}}))
    subprocess.run([go, "build", *flags, "-overlay", overlay, "-o", dest / "birdnet-go", "."], cwd=repo, env=env, check=True)
    subprocess.run([go, "test", "-c", *flags, "-overlay", overlay, "-o", dest / "replay.test",
                    "./" + lab.REPLAY], cwd=repo, env=env, check=True)
    if lab.source_info(repo) != checkout:
        raise ValueError("Checkout changed during compilation. Build again")
    data = {"source": checkout, "target": target, "go": lab.GO_VERSION, "build_tags": lab.TAGS,
            "onnxruntime": lab.runtime_version(repo), "api_listener": "127.0.0.1",
            "replay_sha256": lab.digest(LAB / "replay_test.go"),
            "hour_sweep_sha256": lab.digest(LAB / "hour_sweep_test.go"),
            "binaries": {n: lab.digest(dest / n) for n in ("birdnet-go", "replay.test")}}
    (dest / "build.json").write_text(json.dumps(data, indent=2) + "\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=LAB.parent / "birdnet-go")
    parser.add_argument("--target", default="linux-arm64")
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--zig", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    build(args.repo.resolve(), args.dest.resolve(), args.target, args.zig.resolve() if args.zig else None, args.offline)
