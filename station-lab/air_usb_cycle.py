#!/usr/bin/env python3
"""Inspect the Linux test host's BirdNET dock port or perform one bounded, externally observed USB pulse."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import re
import secrets
import subprocess
import sys
import time

USB = Path("/sys/bus/usb/devices")
GADGET = USB / "3-1.3.3"
HUB = USB / "3-1.3"
SWITCH = USB / "3-1.3:1.0/3-1.3-port3/disable"


def emit(event, **details):
    print(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(), event=event, **details)), flush=True)


def verify():
    if ((GADGET / "product").read_text().strip() != "BirdNET Zero USB"
            or (HUB / "idVendor").read_text().strip() != "0bda"
            or (HUB / "idProduct").read_text().strip() != "5413"):
        raise RuntimeError("The expected BirdNET USB gadget and Dell dock are required.")
    if SWITCH.read_text().strip() != "0":
        raise RuntimeError("The Pi's port already reports disabled.")
    bus = int((HUB / "busnum").read_text())
    device = int((HUB / "devnum").read_text())
    desc = subprocess.run(["lsusb", "-v", "-s", f"{bus:03}:{device:03}"],
                          capture_output=True, text=True, timeout=8, env=dict(os.environ, LC_ALL="C"))
    m = re.search(r"wHubCharacteristic\s+(0x[0-9A-Fa-f]+)", desc.stdout)
    if m is None:
        raise RuntimeError("The hub descriptor requires USB access on the Air. Run inspect locally with sudo.")
    individual = int(m[1],16) & 3 == 1
    emit("descriptor", leaf=GADGET.name, hub=HUB.name, characteristics=m[1], individual_switching=individual)
    if not individual:
        raise RuntimeError("This hub does not advertise individual port power switching.")


def pulse(delay, seed):
    if os.geteuid() != 0:
        raise RuntimeError("A local administrator must authorize the selected port on the Air.")
    verify()
    emit("armed", seed=seed, delay_s=delay, off_s=15)
    time.sleep(delay)
    verify()  # A device might have moved since scheduling.
    timer = f"bird-atlas-port-restore-{os.getpid()}"
    # The Air restores the same leaf if this process or the controlling SSH link disappears.
    subprocess.run(["systemd-run", "--quiet", "--collect", "--unit=" + timer, "--on-active=15s",
                    "--timer-property=AccuracySec=1s", "/bin/sh", "-c", f"echo 0 > {SWITCH}"], check=True)
    try:
        SWITCH.write_text("1\n")
        emit("port_disabled", restore_timer=timer)
        time.sleep(15)
    finally:
        SWITCH.write_text("0\n")
        emit("port_enabled")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect","trial","random"])
    parser.add_argument("--seed", type=int, help="reproduce one random offset of 180 to 300 seconds")
    args = parser.parse_args()
    try:
        if args.action == "inspect":
            verify()
        else:
            seed = args.seed if args.seed is not None else secrets.randbits(32)
            delay = random.Random(seed).randint(180,300) if args.action == "random" else 0
            pulse(delay, seed)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
