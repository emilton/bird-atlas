"""Temperature-controlled CPU quota for a delegated benchmark unit on Linux."""
import csv
import math
import os
from pathlib import Path
import signal
import sys
import threading
import time

SENSOR = Path("/sys/class/thermal/thermal_zone0/temp")
PERIOD_US = 100000


def temperature():
    value = int(SENSOR.read_text()) / 1000
    if not 0 < value < 120:
        raise RuntimeError(f"Unexpected SoC temperature reading {value}")
    return value


def next_quota(quota, temp, target):
    """Quota is percent of one CPU. The deadband prevents rapid toggling."""
    if temp >= target + 2:
        return 15
    if temp >= target:
        return max(20, quota - 20)
    if temp >= target - 0.5:
        return max(25, quota - 5)
    if temp <= target - 2:
        return min(300, quota + 5)
    return quota


class ThermalLimit:
    def __init__(self, target, out):
        if not math.isfinite(target) or not 0 < target < 85:
            raise ValueError("Choose a temperature below the firmware ceiling of 85°C.")
        self.target = target
        self.out = out
        self.stop = threading.Event()
        self.started = time.monotonic()
        self.phase = "cooldown"
        relative = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
        parent = Path("/sys/fs/cgroup") / relative.lstrip("/")
        if not parent.name.startswith("bird-atlas-") or not parent.name.endswith(".service"):
            raise RuntimeError("Run the benchmark in its own bird-atlas systemd unit with Delegate=cpu.")
        control = parent/"supervisor"
        self.detector = parent/"detector"
        control.mkdir()
        self.detector.mkdir()
        (control/"cgroup.procs").write_text(str(os.getpid()))
        (parent/"cgroup.subtree_control").write_text("+cpu")
        self.quota = 100
        self.apply(self.quota)
        self.thread = threading.Thread(target=self.watch, name="birdnet-temperature", daemon=True)

    def apply(self, percent):
        quota_file = self.detector/"cpu.max"
        quota_file.write_text(f"{percent * 1000} {PERIOD_US}")
        if quota_file.read_text().split() != [str(percent * 1000), str(PERIOD_US)]:
            raise RuntimeError("The kernel did not apply the detector quota.")
        self.quota = percent

    def start(self):
        while temperature() > self.target - 2:
            if time.monotonic() - self.started > 1200:
                raise RuntimeError("The idle Pi could not cool to the start temperature.")
            time.sleep(2)
        self.thread.start()

    def watch(self):
        try:
            with (self.out/"thermal-control.csv").open("x", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["elapsed_s","phase","soc_temp_c","cpu_quota_pct_one_core","periods_throttled","throttled_us","detector_cpu_us","processes_in_quota_group"])
                while True:
                    temp = temperature()
                    new = next_quota(self.quota, temp, self.target)
                    if new != self.quota:
                        self.apply(new)
                    stats = dict(line.split() for line in (self.detector/"cpu.stat").read_text().splitlines())
                    writer.writerow([round(time.monotonic()-self.started, 2), self.phase, temp,
                                     self.quota, stats["nr_throttled"], stats["throttled_usec"],
                                     stats["usage_usec"], len((self.detector/"cgroup.procs").read_text().split())])
                    stream.flush()
                    if self.stop.wait(1):
                        break
        except Exception as error:
            print(f"Thermal control failed: {error}", file=sys.stderr, flush=True)
            os.kill(os.getpid(), signal.SIGTERM)

    def prefix(self):
        return [sys.executable, str(Path(__file__).resolve()), str(self.detector)]

    def close(self):
        self.stop.set()
        self.thread.join()


if __name__ == "__main__":
    # Move before exec so the model, FFmpeg children and subsequent threads all
    # inherit the quota. The timed fixture source stays in the supervisor leaf.
    group = Path(sys.argv[1])
    if group.name != "detector" or group.parent.name == "" or group.parts[:4] != ("/", "sys", "fs", "cgroup"):
        raise ValueError("Invalid benchmark CPU group")
    (group/"cgroup.procs").write_text(str(os.getpid()))
    os.execv(sys.argv[2], sys.argv[2:])
