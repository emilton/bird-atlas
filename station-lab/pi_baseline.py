#!/usr/bin/env python3
"""Record Linux host metrics while exercising BirdNET-Go from a phone."""
import argparse
import csv
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import time


def systemd_state(*args):
    try:
        result = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return result.stdout.strip() or "unknown"


def sample(proc):
    with (proc / "meminfo").open() as stream:
        mem = {parts[0].rstrip(":"): int(parts[1]) for parts in map(str.split, stream)}
    with (proc / "vmstat").open() as stream:
        vm = dict(line.split() for line in stream if line.startswith(("pswpin ", "pswpout ")))
    return {
        "mem_available_mib": round(mem["MemAvailable"] / 1024, 2),
        "swap_used_mib": round((mem["SwapTotal"] - mem["SwapFree"]) / 1024, 2),
        "swap_in_pages_total": int(vm["pswpin"]),
        "swap_out_pages_total": int(vm["pswpout"]),
    }


def collect(out, seconds, interval, context, read_sample, clock=time.monotonic, sleep=time.sleep):
    start = clock()
    writer = None
    while True:
        row = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "elapsed_s": round(clock() - start, 3), **context, **read_sample()}
        if writer is None:
            writer = csv.DictWriter(out, fieldnames=list(row))
            writer.writeheader()
        writer.writerow(row)
        out.flush()
        now = clock()
        if now >= start + seconds:
            return
        # A slow write can miss a sample. Wait for the next real interval.
        deadline = min(start + (math.floor((now - start) / interval) + 1) * interval, start + seconds)
        sleep(max(0, deadline - now))


def plot(inputs, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (memory, paging) = plt.subplots(2, 1, sharex=True, figsize=(8, 5.5), layout="constrained")
    for csv_path in inputs:
        with csv_path.open(newline="") as source:
            rows = list(csv.DictReader(source))
        if len(rows) < 2 or len({r["boot_id"] for r in rows}) != 1:
            raise ValueError(f"{csv_path} needs at least two samples from one boot")
        elapsed = [float(r["elapsed_s"]) for r in rows]
        pages = [int(r["swap_in_pages_total"]) + int(r["swap_out_pages_total"]) for r in rows]
        rates = []
        for i in range(1, len(rows)):
            seconds = elapsed[i] - elapsed[i-1]
            if seconds <= 0 or pages[i] < pages[i-1]:
                raise ValueError(f"Time or page counters went backwards in {csv_path}")
            rates.append((pages[i] - pages[i-1]) * int(rows[i]["page_bytes"]) / (1024 * seconds))
        line, = memory.plot(elapsed, [float(r["mem_available_mib"]) for r in rows],
                            label=rows[0]["label"])
        paging.stairs(rates, elapsed, color=line.get_color(), baseline=None)
    fig.suptitle("Raspberry Pi station memory and paging", fontweight="bold")
    memory.set_ylabel("Available memory (MiB)")
    paging.set_ylabel("Swap in + out (KiB/s)")
    paging.set_xlabel("Elapsed time (seconds)")
    for ax in (memory, paging):
        ax.set_ylim(bottom=0)
        ax.grid(axis="y", alpha=.25)
    memory.legend(frameon=False)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser("record", help="sample the Linux station")
    record.add_argument("--label", required=True, help="a name for this boot and workload")
    record.add_argument("--seconds", type=int, default=120)
    record.add_argument("--interval", type=int, default=5, help="seconds between samples")
    record.add_argument("--out", type=Path, help="new CSV file (default: standard output)")
    chart = commands.add_parser("plot", help="plot one or more station CSVs with Matplotlib")
    chart.add_argument("csvs", type=Path, nargs="+")
    chart.add_argument("--out", type=Path, required=True, help="output figure, e.g. comparison.png")
    args = parser.parse_args()
    if args.command == "plot":
        return plot(args.csvs, args.out)
    if sys.platform != "linux":
        parser.exit(2, "Run the collector on the Linux station.\n")
    if args.seconds <= 0 or args.interval <= 0:
        parser.error("duration and interval must be positive")
    proc = Path("/proc")
    context = {
        "label": args.label, "architecture": platform.machine(), "kernel": platform.release(),
        "boot_id": (proc / "sys/kernel/random/boot_id").read_text().strip(),
        "boot_target": systemd_state("get-default"),
        "display_manager": systemd_state("is-active", "display-manager.service"),
        "page_bytes": os.sysconf("SC_PAGE_SIZE"),
    }
    if args.out:
        with args.out.open("x", newline="") as out:
            collect(out, args.seconds, args.interval, context, lambda: sample(proc))
    else:
        collect(sys.stdout, args.seconds, args.interval, context, lambda: sample(proc))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
