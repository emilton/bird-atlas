#!/usr/bin/env python3
"""Repeat paired station replays and save the data and chart as one benchmark."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from records import write_csvs

LAB = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new directory for this benchmark")
    parser.add_argument("--threads", nargs="+", type=int, default=[3, 2])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--prepared", action="store_true", help="reuse verified binaries for the warm-up too")
    parser.add_argument("--data-only", action="store_true", help="write JSON and CSVs without installing plot dependencies")
    args = parser.parse_args()
    if args.repeats < 1 or len(set(args.threads)) != len(args.threads) or not all(1 <= n <= 64 for n in args.threads):
        parser.error("Use positive repeats and distinct thread counts between 1 and 64")
    dest = args.out.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    extra = ["--fixture", str(args.fixture.resolve())] if args.fixture else []
    # Warm build, OS cache and native runtime paths once before collecting the series.
    warm_args = ["--prepared"] if args.prepared else []
    subprocess.run([sys.executable, LAB / "lab.py", "run", *warm_args, "--threads", str(args.threads[0]), *extra], check=True)
    run_paths = []
    for i in range(args.repeats):
        order = args.threads if i % 2 == 0 else list(reversed(args.threads))
        overlaps = ["1.5", "0"] if i % 2 == 0 else ["0", "1.5"]
        for threads in order:
            print(f"Repeat {i+1}/{args.repeats}, {threads} inference threads", flush=True)
            finished = subprocess.check_output([sys.executable, LAB / "lab.py", "run", "--prepared",
                                                "--threads", str(threads), "--overlap", *overlaps, *extra], text=True)
            original = Path(finished.splitlines()[-1])
            copy = dest / f"{threads}-threads" / original.parent.name
            copy.mkdir(parents=True)
            shutil.copyfile(original, copy / "result.json")
            run_paths.append((f"{threads} threads", copy / "result.json"))
    if args.data_only:
        write_csvs(dest, [(label, json.loads(path.read_text())) for label, path in run_paths])
        print(f"Saved {len(run_paths)} runs and both CSV tables in {dest}")
        return
    series = []
    for n in args.threads:
        series.extend(["--series", f"{n} threads", str(dest / f"{n}-threads")])
    subprocess.run([LAB / "plot.sh", "--out", dest, *series], check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
