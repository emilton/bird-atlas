"""Coordinate setup over a private local socket; the web process never runs as root."""
import grp
import hmac
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import time

import dbus
from network import AP_ID, AP_IP, Radio, credentials

RUN = Path("/run/bird-atlas-wifi")
STATE = RUN / "status.json"
SOCKET = RUN / "control"
PRIVATE = Path("/var/lib/bird-atlas-wifi/device.json")


def serve(user):
    keys = json.loads(PRIVATE.read_text())
    radio = Radio()
    ap = radio.setup_profile(keys["password"])
    networks = radio.nearby(scan=True)
    if not networks and STATE.is_file():
        # The single radio may have no scan results while it is hosting phones.
        try:
            networks = json.loads(STATE.read_text()).get("networks", [])
        except (OSError, ValueError):
            pass
    has_home = any(v.get("802-11-wireless", {}).get("mode", "infrastructure") == "infrastructure"
                   and v["connection"]["type"] == "802-11-wireless" for _, v in radio.profiles())
    deadline = time.monotonic() + (50 if has_home else 8)
    lease_server = None
    pending = None
    message = ""
    next_scan = 0
    last = {}
    failed_codes = []

    def status(mode, address):
        nonlocal last
        data = {"mode": mode, "address": address, "message": message, "networks": networks}
        if data != last:
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.chmod(0o644)
            tmp.replace(STATE)
            last = data

    def stop_dhcp():
        nonlocal lease_server
        if lease_server is not None:
            lease_server.terminate()
            lease_server.wait(timeout=5)
            lease_server = None

    def start_dhcp():
        nonlocal lease_server
        if lease_server and lease_server.poll() is None:
            return
        lease_server = subprocess.Popen([
            "/usr/sbin/dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null", "--interface=wlan0",
            "--bind-interfaces", "--except-interface=lo", "--listen-address="+AP_IP, "--no-resolv",
            "--no-hosts", "--address=/#/"+AP_IP, "--local=/#/", "--dhcp-authoritative",
            "--dhcp-range=192.168.4.20,192.168.4.150,255.255.255.0,1h",
            "--dhcp-option=option:router,"+AP_IP, "--dhcp-option=option:dns-server,"+AP_IP,
            "--dhcp-leasefile=/var/lib/bird-atlas-wifi/dhcp.leases", "--pid-file=",
        ])

    SOCKET.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(SOCKET))
        os.chown(SOCKET, 0, grp.getgrnam(user).gr_gid)
        SOCKET.chmod(0o660)
        listener.listen(4)
        try:
            while True:
                now = time.monotonic()
                if pending and now >= pending[0]:
                    _, ssid, password, hidden = pending
                    pending = None
                    stop_dhcp()
                    status("joining", "")
                    try:
                        joined = radio.join(ssid, password, hidden)
                    except dbus.DBusException:
                        joined = False
                    del password
                    message = "" if joined else "Couldn’t join that network. Check the name and password, then try again."
                    if not joined:
                        radio.activate(ap, 20)
                    deadline = time.monotonic() + 16
                active, address = radio.active()
                if active == AP_ID and address == AP_IP:
                    mode = "hotspot"
                    start_dhcp()
                elif active and address:
                    mode = "home"
                    stop_dhcp()
                    if now >= next_scan:
                        networks = radio.nearby()
                        next_scan = now + 30
                    deadline = now + 35
                else:
                    mode = "waiting"
                    stop_dhcp()
                    cached = radio.nearby()
                    if cached:
                        networks = cached
                    if not pending and now >= deadline:
                        deadline = now + 20
                        radio.activate(ap, 20)
                        continue
                try:
                    radio.publish(address)
                except dbus.DBusException:
                    radio.published = None  # Retry after avahi or the link restarts.
                status("joining" if pending else mode, address)
                timeout = max(0.0, min(3.0, pending[0]-now)) if pending else 3.0
                if not select.select([listener], [], [], timeout)[0]:
                    continue
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(2)
                    try:
                        raw = conn.makefile("rb").readline(4097)
                        if len(raw) > 4096:
                            raise ValueError("Request too large.")
                        req = json.loads(raw)
                        trusted_link = req.get("local") is True or (mode == "hotspot" and req.get("setup") is True)
                        if not trusted_link:
                            failed_codes = [t for t in failed_codes if now-t < 300]
                            if len(failed_codes) >= 8:
                                raise ValueError("Wait five minutes before trying another setup code.")
                            owner = req.get("owner", "")
                            if not isinstance(owner, str) or not hmac.compare_digest(owner.encode(), keys["owner"].encode()):
                                failed_codes.append(now)
                                raise ValueError("Enter the device setup code printed on the label.")
                        if req.get("op") == "authorize":
                            response = {"ok": True}
                        elif req.get("op") == "join":
                            if pending:
                                raise ValueError("A network change is already in progress.")
                            credentials(req.get("ssid"), req.get("password"))
                            pending = (time.monotonic()+4, req["ssid"], req["password"], req.get("hidden") is True)
                            message = "Joining home Wi-Fi. Reconnect your phone to that network and open birdatlas.local."
                            status("joining", address)
                            response = {"ok": True, "message": message}
                        else:
                            raise ValueError("Unknown request.")
                        del req, raw
                    except (ValueError, TypeError, OSError, AttributeError) as err:
                        response = {"error": str(err) if isinstance(err, ValueError) else "Invalid request."}
                    try:
                        conn.sendall(json.dumps(response).encode()+b"\n")
                    except OSError:
                        pass
        finally:
            stop_dhcp()


if __name__ == "__main__":
    serve(sys.argv[1])
