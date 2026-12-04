"""Persistent detector profile and a loopback-only settings page for the station."""
import argparse
import base64
from datetime import datetime, timezone
import fcntl
from functools import lru_cache
from getpass import getpass
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import tempfile
from screen_preview import current_frame, frame_path
import station_status
from urllib.parse import urlsplit

DEFAULT = 0.75
DEFAULT_THRESHOLD = 0.60
PORT = 8765
DASHBOARD = os.environ.get("BIRD_ATLAS_PUBLIC_ORIGIN", "https://atlas.example.invalid")
CATALOG = Path(__file__).with_name("detector-birds.json")
if not CATALOG.is_file():  # Source checkout; the Pi kit keeps the catalogue beside this file.
    CATALOG = Path(__file__).resolve().parents[2] / "activity-mockup/detector-birds.json"


def overlap_value(value):
    try:
        seconds = float(value)
    except (ValueError, TypeError, OverflowError):
        seconds = math.nan
    if isinstance(value, bool) or not math.isfinite(seconds) or not 0 <= seconds <= 2.9:
        raise ValueError("Enter a number of seconds between 0 and 2.9.")
    return seconds


def confidence(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Confidence must be a number between 0 and 1.")
    return float(value)


@lru_cache(maxsize=1)
def bird_names():
    return {scientific.casefold(): scientific for scientific, common in json.loads(CATALOG.read_text())}


def profile(value=DEFAULT):
    return {"window_s": 3, "overlap_s": overlap_value(value), "threshold": DEFAULT_THRESHOLD, "species_thresholds": {}}


def validate(data, previous):
    if not isinstance(data, dict) or set(data) - set(previous) or data.get("window_s") != 3 or "overlap_s" not in data:
        raise ValueError("Expected a detector profile with a three-second window and an overlap.")
    merged = {**previous, **data}
    overrides = merged["species_thresholds"]
    if not isinstance(overrides, dict):
        raise ValueError("Expected a mapping of bird names to confidence thresholds.")
    canonical = {}
    for name, value in overrides.items():
        species = bird_names().get(name.casefold()) if isinstance(name, str) else None
        if species is None or species in canonical:
            raise ValueError(f"Unknown or duplicate BirdNET species: {name}")
        canonical[species] = confidence(value)
    return {"window_s": 3, "overlap_s": overlap_value(merged["overlap_s"]),
            "threshold": confidence(merged["threshold"]), "species_thresholds": canonical}


def location():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bird-atlas" / "detector.json"


def set_password():
    if not hasattr(hashlib, "scrypt"):
        raise SystemExit("This Python build needs OpenSSL scrypt support to set a station password.")
    password = getpass("New station settings password: ").encode()
    if not 0 < len(password) <= 256 or password != getpass("Confirm password: ").encode():
        raise SystemExit("Enter matching passwords of 1 to 256 UTF-8 bytes.")
    path = location().with_name("settings-password.scrypt")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    salt = os.urandom(16)
    digest = hashlib.scrypt(password, salt=salt, n=16384, r=8, p=1, dklen=32)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(f"{salt.hex()}:{digest.hex()}\n")
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def state():
    try:
        data = json.loads(location().read_text())
    except FileNotFoundError:
        return profile(), []
    history = data.pop("history", [])
    # Overlap-only profiles were run with a hardcoded 0.70 cutoff.
    return validate(data, {**profile(), "threshold": 0.70}), history


def read():
    return state()[0]


def revision(data):
    return '"' + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() + '"'


class ProfileChanged(ValueError):
    pass


def write(data, expected=None):
    dest = location()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before, history = state()
        if expected is not None and revision(before) != expected:
            raise ProfileChanged("The profile changed in another window. Reload before saving.")
        after = validate(data, before)
        if before == after and dest.exists():
            return after
        changes = {k: [before[k], after[k]] for k in ("overlap_s", "threshold") if before[k] != after[k]}
        old, new = before["species_thresholds"], after["species_thresholds"]
        birds = {k: [old.get(k), new.get(k)] for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)}
        if birds:
            changes["species_thresholds"] = birds
        if changes:
            history.append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "changes": changes})
        with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", delete=False) as f:
            tmp = Path(f.name)
        try:
            with tmp.open("w") as f:
                json.dump({**after, "history": history[-50:]}, f, allow_nan=False)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
        return after


class Handler(BaseHTTPRequestHandler):
    timeout = 8

    def send(self, status, mime, content, etag=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if etag:
            self.send_header("ETag", etag)
        if self.path == "/api/status" and self.headers.get("Origin") == DASHBOARD:
            self.send_header("Access-Control-Allow-Origin", DASHBOARD)
            self.send_header("Vary", "Origin")
            if self.command == "OPTIONS":
                self.send_header("Access-Control-Allow-Methods", "GET")
                self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        self.wfile.write(content)

    def local_host(self):
        return self.headers.get("Host") in {f"{name}:{self.server.server_port}" for name in ("127.0.0.1", "localhost")}

    def do_OPTIONS(self):
        if not (self.local_host() and self.path == "/api/status" and self.headers.get("Origin") == DASHBOARD
                and self.headers.get("Access-Control-Request-Method") == "GET"):
            return self.send_error(403)
        self.send(204, "text/plain", b"")

    def do_GET(self):
        if not self.local_host():
            return self.send_error(403)
        url = urlsplit(self.path)
        path = url.path
        if path in ("/", "/detector.html", "/settings.html", "/status.html"):
            page = "status.html" if path == "/status.html" else "settings.html"
            html = Path(__file__).with_name(page).read_text().replace('href="index.html"', 'href="/settings.html"')
            self.send(200, "text/html; charset=utf-8", html.replace('data-device="preview"', 'data-device="connected"').encode())
        elif path in ("/station.css", "/field-guide/assets/mast.css"):
            self.send(200, "text/css; charset=utf-8", Path(__file__).with_name(Path(path).name).read_bytes())
        elif path == "/api/display/current.png":
            try:
                frame = current_frame(frame_path())
            except OSError:
                return self.send(503, "text/plain", b"Display unavailable")
            self.send(200 if frame else 204, "image/png", frame)
        elif self.path == "/api/status":
            origin = self.headers.get("Origin")
            if origin and origin not in (DASHBOARD, "http://" + self.headers["Host"]):
                return self.send_error(403)
            payload = json.dumps(station_status.cached_snapshot(read()), allow_nan=False).encode()
            self.send(200, "application/json", payload)
        elif self.path == "/api/detector":
            active = read()
            self.send(200, "application/json", json.dumps(active).encode(), revision(active))
        elif self.path == "/api/detector?station-mode=1":
            import station_mode
            active = station_mode.read()
            self.send(200, "application/json", json.dumps(active).encode(), station_mode.revision(active))
        elif self.path == "/api/detector/history":
            self.send(200, "application/json", json.dumps(state()[1][::-1]).encode())
        elif self.path == "/detector-birds.json":
            self.send(200, "application/json", CATALOG.read_bytes())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/portal/presence":
            import portal_presence
            return portal_presence.serve(self)
        public_save = self.path == "/api/public/detector"
        if self.path != "/api/detector" and not public_save:
            return self.send_error(404)
        if not self.local_host() or self.headers.get("Origin") != "http://" + self.headers["Host"]:
            return self.send_error(403)
        verifier = location().with_name("settings-password.scrypt")
        try:
            stored = verifier.read_text()
        except FileNotFoundError:
            if public_save:
                return self.send(503, "application/json", b'{"error":"Settings saves are unavailable."}')
            stored = None
        except OSError:
            return self.send(503, "application/json", b'{"error":"Settings saves are unavailable."}')
        if stored is not None:
            if not hasattr(hashlib, "scrypt"):
                return self.send(503, "application/json", b'{"error":"Settings saves are unavailable."}')
            try:
                salt_hex, digest_hex = stored.strip().split(":")
                salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
                if len(salt) != 16 or len(expected) != 32:
                    raise ValueError("Invalid verifier")
            except ValueError:
                return self.send(503, "application/json", b'{"error":"Settings saves are unavailable."}')
            try:
                supplied = base64.b64decode(self.headers.get("X-Bird-Atlas-Password", ""), validate=True)
            except ValueError:
                supplied = b""
            if not (0 < len(supplied) <= 256 and hmac.compare_digest(expected, hashlib.scrypt(
                    supplied, salt=salt, n=16384, r=8, p=1, dklen=32))):
                return self.send(401, "application/json", b'{"error":"The settings password is required."}')
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 1024 * 1024:
                raise ValueError("Expected a JSON detector profile.")
            body = json.loads(self.rfile.read(size))
            if isinstance(body, dict) and set(body) == {"station_mode"}:
                import station_mode
                try:
                    data = station_mode.write(body["station_mode"], self.headers.get("If-Match"))
                except station_mode.ModeChanged as error:
                    return self.send(412, "application/json", json.dumps({"error": str(error)}).encode())
                import sys
                if "playback" in sys.modules:
                    sys.modules["playback"].set_enabled(not data["embedded"])
                return self.send(200, "application/json", json.dumps(data).encode(), station_mode.revision(data))
            data = write(body, self.headers.get("If-Match"))
        except ProfileChanged as error:
            return self.send(412, "application/json", json.dumps({"error": str(error)}).encode())
        except (TypeError, ValueError) as error:
            return self.send(400, "application/json", json.dumps({"error": str(error)}).encode())
        self.send(200, "application/json", json.dumps(data).encode(), revision(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--import-profile", type=Path)
    mode.add_argument("--set-password", action="store_true", help="set the password for station settings saves")
    args = parser.parse_args()
    if args.set_password:
        set_password()
    elif args.import_profile:
        print(json.dumps(write(json.loads(args.import_profile.read_text()))))
    else:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.serve_forever()
