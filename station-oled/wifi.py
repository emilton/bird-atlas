"""Local radio status for the Raspberry Pi listening screen."""
from contextlib import contextmanager
from dataclasses import dataclass
import re
import shutil
import subprocess
from threading import Event, Thread
from time import monotonic
from typing import Optional


IW = shutil.which("iw") or "/usr/sbin/iw"


@dataclass(frozen=True)
class WifiStatus:
    mode: str = "unknown"
    ssid: str = ""
    dbm: Optional[float] = None

    @property
    def label(self):
        if self.mode == "client":
            return self.ssid or "Wi-Fi"
        return {"hotspot": "Local", "offline": "No WiFI"}.get(self.mode, "Wi-Fi ?")

    @property
    def bars(self):
        if self.mode == "hotspot":
            return 4
        if self.dbm is None:
            return 0
        return 1 + sum(self.dbm >= threshold for threshold in (-80, -70, -60))


def iw(*args):
    try:
        result = subprocess.run([IW, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=1, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    # Some drivers report the association even when signal statistics are unavailable.
    return result.stdout if result.returncode == 0 or result.stdout else None


def read_wifi():
    inventory = iw("dev")
    if inventory is None:
        return WifiStatus()
    # Separate named interfaces from virtual P2P devices, which can share a radio.
    clients = []
    for block in re.split(rb"(?m)^[ \t]*(?=Interface |Unnamed/non-netdev interface|phy#)", inventory):
        header, _, details = block.partition(b"\n")
        if not header.startswith(b"Interface "):
            continue
        mode = re.search(rb"(?m)^[ \t]*type ([^\n]+)$", details)
        ssid = re.search(rb"(?m)^[ \t]*ssid (.+)$", details)
        if mode and mode[1] == b"AP" and ssid:
            return WifiStatus("hotspot")
        if mode and mode[1] == b"managed":
            clients.append((header[len(b"Interface "):], ssid[1] if ssid else b""))

    fallback = WifiStatus("offline")
    for interface, configured_ssid in clients:
        link = iw("dev", interface, "link")
        if link is None:
            fallback = WifiStatus()
            continue
        if not link.startswith(b"Connected to "):
            continue
        ssid = re.search(rb"(?m)^[ \t]*SSID: (.+)$", link)
        raw = ssid[1] if ssid else configured_ssid
        raw = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m[1], 16)]), raw)
        name = "".join(ch if ch.isprintable() else "?" for ch in raw.decode("utf-8", errors="replace"))
        signal = re.search(rb"(?m)^[ \t]*signal: (-?\d+(?:\.\d+)?) dBm", link)
        return WifiStatus("client", name, float(signal[1]) if signal else None)
    return fallback


@contextmanager
def watch_wifi():
    """Refresh on demand while the listening footer is visible."""
    status = WifiStatus()
    stop = Event()
    requested = Event()
    next_sample = 0.0

    def sample():
        nonlocal status
        while True:
            requested.wait()
            requested.clear()
            if stop.is_set():
                return
            status = read_wifi()

    def current():
        nonlocal next_sample
        now = monotonic()
        if now >= next_sample:
            next_sample = now + 5
            requested.set()
        return status

    worker = Thread(target=sample, name="oled-wifi", daemon=True)
    worker.start()
    try:
        yield current
    finally:
        stop.set()
        requested.set()
        worker.join()
