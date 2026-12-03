#!/usr/bin/env python3
"""Test direct and home associations on two Linux simulated radios, leaving wlan0 on the LAN."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, "/opt/bird-atlas-wifi")
import dbus
import network


def run(*cmd):
    return subprocess.check_output(cmd, text=True, timeout=45).strip()


def wireless():
    return {p.name for p in Path("/sys/class/net").iterdir() if (p / "phy80211").exists()}


def radio(interface):
    network.IFACE = interface
    return network.Radio()


def stop(proc):
    proc.terminate()
    proc.wait(timeout=5)


def association(ap_dev, client_dev, ssid, setup_address, tag):
    network.AP_IP = setup_address
    network.AP_ID = "Bird Atlas bench AP " + tag
    network.HOME_ID = "Bird Atlas bench client " + tag
    password = secrets.token_urlsafe(20)
    prefix = setup_address.rsplit(".", 1)[0]
    with ExitStack() as cleanup:
        ap = radio(ap_dev)
        profile, _ = ap.create(ssid, password, setup=True)
        cleanup.callback(profile.Delete)
        if not ap.activate(profile, 25):
            raise RuntimeError("Simulated AP did not start")
        temp = cleanup.enter_context(tempfile.TemporaryDirectory())
        dhcp = subprocess.Popen(["/usr/sbin/dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null",
                                 "--port=0", "--bind-interfaces", "--interface=" + ap_dev,
                                 f"--dhcp-range={prefix}.20,{prefix}.40,255.255.255.0,2m",
                                 "--dhcp-option=3", "--dhcp-option=6", "--pid-file=",
                                 f"--dhcp-leasefile={temp}/leases"], stdout=subprocess.DEVNULL)
        cleanup.callback(stop, dhcp)
        client = radio(client_dev)
        # Suppress station-hotspot filtering when the virtual interface represents a phone scanning.
        network.AP_NAME = "not-the-client"
        for _ in range(20):
            if ssid in client.nearby(scan=True):
                break
            time.sleep(1)
        if dhcp.poll() is not None or not client.join(ssid, password, False):
            raise RuntimeError("Simulated client did not join")
        saved, values = next((p, v) for p, v in client.profiles()
                             if v["connection"]["id"] == network.HOME_ID
                             and v["connection"].get("interface-name") == client_dev)
        cleanup.callback(saved.Delete)
        active, address = client.active()
        auto = run("nmcli", "-g", "connection.autoconnect", "connection", "show", "uuid",
                   str(values["connection"]["uuid"]))
        if active != network.HOME_ID or not address.startswith(prefix + ".") or auto != "yes":
            raise RuntimeError("Wrong DHCP lease or saved-profile state")
        # Avahi ownership is limited to the simulated station's interface.
        is_setup = ssid == "BirdAtlas"
        station, iface, target = (ap, ap_dev, setup_address) if is_setup else (client, client_dev, address)
        network.IFACE = iface
        station.publish(target)
        cleanup.callback(station.publish, "")
        time.sleep(2)
        av = "org.freedesktop.Avahi"
        server = dbus.Interface(station.bus.get_object(av, "/"), av + ".Server")
        answer = server.ResolveHostName(socket.if_nametoindex(iface), 0, "birdatlas.local", 0, 0)
        if str(answer[4]) != target:
            raise RuntimeError("Wrong advertised address")
        run("nmcli", "device", "disconnect", client_dev)
        network.IFACE = client_dev
        if not client.activate(saved, 30):
            raise RuntimeError("Saved-profile reactivation failed")
        print(json.dumps(dict(mode="direct" if is_setup else "home", associated=True,
                              dhcp=True, published_name=True, saved_reactivation=True)), flush=True)


def main():
    os.environ["PATH"] += ":/usr/sbin:/sbin"
    original = wireless()
    if Path("/sys/module/mac80211_hwsim").exists():
        sys.exit("Another virtual-radio test is active.")
    if any(run("ip", "route", "show", "exact", cidr) for cidr in ("192.168.4.0/24", "10.123.47.0/24")):
        sys.exit("A bench subnet is already in use.")
    run("modprobe", "mac80211_hwsim", "radios=2")
    try:
        run("udevadm", "settle")
        extra = sorted(wireless() - original)
        if len(extra) != 2 or "wlan0" in extra:
            raise RuntimeError("Cannot identify two dedicated virtual radios")
        for dev in extra:
            run("nmcli", "device", "set", dev, "managed", "yes")
            for entry in (Path("/sys/class/net") / dev / "phy80211").resolve().glob("rfkill*"):
                if (entry/"soft").read_text().strip() == "1":
                    run("rfkill", "unblock", (entry/"index").read_text().strip())
        for _ in range(20):
            if all(int(run("nmcli", "-g", "GENERAL.STATE", "device", "show", dev).split()[0]) >= 30 for dev in extra):
                break
            time.sleep(1)
        tag = uuid.uuid4().hex[:8]
        association(extra[0], extra[1], "BirdAtlas", "192.168.4.1", tag+"-direct")
        association(extra[1], extra[0], "AtlasHome-"+tag, "10.123.47.1", tag+"-home")
    finally:
        run("modprobe", "-r", "mac80211_hwsim")


if __name__ == "__main__":
    main()
