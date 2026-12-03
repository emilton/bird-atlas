"""Configure the Pi recorder's native Home Assistant MQTT discovery."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from urllib.parse import urlsplit


def profile_path():
    return Path.home() / ".config/bird-atlas/mqtt.json"


def station_id():
    # BirdNET-Go uses main.name as its MQTT client ID and discovery namespace.
    machine = Path("/etc/machine-id").read_text().strip()
    if not machine:
        raise ValueError("The station has no machine ID.")
    return "birdatlas_" + hashlib.sha256(("bird-atlas-mqtt:" + machine).encode()).hexdigest()[:12]


def make_profile(broker, username, password, ca_file=None):
    url = urlsplit(broker)
    if (url.scheme not in {"tcp", "mqtts", "tls", "ssl"} or not url.hostname
            or not url.port or url.username is not None or url.password is not None
            or url.path or url.query or url.fragment or any(ch.isspace() for ch in broker)):
        raise ValueError("Use tcp://HOST:1883 or mqtts://HOST:8883, with credentials entered separately.")
    if ca_file and (url.scheme == "tcp" or not ca_file.is_file()):
        raise ValueError("A private CA must be a readable certificate file used with a TLS broker.")
    if username and not password:
        raise ValueError("Enter the broker password for this username.")
    return {"node": station_id(), "broker": broker, "username": username, "password": password,
            "ca": str(ca_file.resolve()) if ca_file else "", "name": "Bird Atlas " + socket.gethostname()}


def save(profile, path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        try:
            json.dump(profile, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def read_profile():
    try:
        return json.loads(profile_path().read_text())
    except FileNotFoundError:
        return None


def apply(config, profile):
    """Merge settings we own. A station without a profile keeps its original config."""
    if profile is None:
        return False
    mqtt = config["realtime"].setdefault("mqtt", {})
    desired = {"enabled": bool(profile), "username": "", "password": ""}
    discovery = {"enabled": bool(profile)}
    changed = False
    if profile:
        node = profile["node"]
        changed = config["main"].get("name") != node
        config["main"]["name"] = node
        desired.update(broker=profile["broker"], username=profile["username"], password=profile["password"],
                       topic="birdatlas/" + node.removeprefix("birdatlas_"), retain=False)
        tls = mqtt.setdefault("tls", {})
        tls_options = {"enabled": urlsplit(profile["broker"]).scheme != "tcp",
                       "insecureskipverify": False, "cacert": profile["ca"]}
        changed |= any(tls.get(k) != v for k, v in tls_options.items())
        tls.update(tls_options)
        discovery.update(discovery_prefix="homeassistant", device_name=profile["name"])
    ha = mqtt.setdefault("homeassistant", {})
    changed |= any(ha.get(k) != v for k, v in discovery.items())
    ha.update(discovery)
    changed |= any(mqtt.get(k) != v for k, v in desired.items())
    mqtt.update(desired)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--broker", help="Broker URL, e.g. mqtts://broker.local:8883")
    group.add_argument("--disable", action="store_true", help="Disable MQTT on the next recorder start")
    group.add_argument("--station-id", action="store_true", help="Print the identifier for broker setup")
    parser.add_argument("--username", default="", help="Broker account; prompts privately for its password")
    parser.add_argument("--ca-file", type=Path, help="CA certificate for a private TLS broker")
    parser.add_argument("--password-stdin", action="store_true", help="Read one password line from a pipe")
    args = parser.parse_args()
    if not args.broker and (args.username or args.ca_file or args.password_stdin):
        parser.error("Broker credentials and certificates require --broker")
    if args.station_id:
        print(station_id())
        return
    if args.password_stdin and (not args.username or sys.stdin.isatty()):
        parser.error("--password-stdin requires --username and a pipe")
    password = ""
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    elif args.username:
        if not sys.stdin.isatty():
            parser.error("Use ssh -t for the password prompt, or pass --password-stdin.")
        password = getpass.getpass("MQTT broker password: ")
    profile = make_profile(args.broker, args.username, password, args.ca_file) if args.broker else {}
    save(profile, profile_path())
    if profile:
        print("Detection topic: birdatlas/" + profile["node"].removeprefix("birdatlas_"))
    print("MQTT settings saved. Apply with: sudo systemctl restart bird-atlas-recorder@$(id -un)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
