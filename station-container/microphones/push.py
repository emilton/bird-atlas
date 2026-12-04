"""Persistent, opt-in Web Push for the station's shared starred birds."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import base64
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import socketserver
import sqlite3
import threading
import time
import requests
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import webpush, WebPushException

ROOT = Path(os.environ.get("BIRD_ATLAS_PUSH_STATE", Path.home() / ".local/share/bird-atlas-microphones/state/push"))
ORIGIN = os.environ.get("BIRD_ATLAS_PUBLIC_ORIGIN", "__PUBLIC_ORIGIN__")
CONTROLLER = ROOT.parent / "control.sock"
ZONE = ZoneInfo("America/Chicago")
LOCK = threading.RLock()
STOP = threading.Event()
COOLDOWN = 15 * 60


def database():
    con = sqlite3.connect(ROOT / "push.sqlite3", timeout=5)
    con.execute("PRAGMA foreign_keys=ON")
    return con


def initialize():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(database()) as con, con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS subscriptions (
          id TEXT PRIMARY KEY, data TEXT NOT NULL, token TEXT NOT NULL, since REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS deliveries (
          subscription TEXT REFERENCES subscriptions(id) ON DELETE CASCADE,
          event TEXT, species TEXT, at REAL, sent REAL, attempts INTEGER DEFAULT 0,
          retry REAL DEFAULT 0, PRIMARY KEY(subscription,event));
        """)
    key = ROOT / "vapid.pem"
    if not key.exists():
        private = ec.generate_private_key(ec.SECP256R1())
        with key.open("xb") as out:
            out.write(private.private_bytes(serialization.Encoding.PEM,
                      serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return serialization.load_pem_private_key(key.read_bytes(), password=None)


def config():
    with closing(database()) as con:
        stars = con.execute("SELECT value FROM settings WHERE key='stars'").fetchone()
    public = KEY.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"publicKey": base64.urlsafe_b64encode(public).decode().rstrip("="),
            "stars": json.loads(stars[0]) if stars else None, "cooldownMinutes": COOLDOWN // 60}


def star_list(values):
    if not isinstance(values, list) or len(values) > 2500 or any(
            not isinstance(v, str) or not 1 <= len(v) <= 150 or not v.isprintable() for v in values):
        raise ValueError("Choose birds using the stars in Activity or Register.")
    return sorted(set(values))


def save_stars(con, values):
    values = star_list(values)
    previous = con.execute("SELECT value FROM settings WHERE key='star-since'").fetchone()
    before = json.loads(previous[0]) if previous else {}
    since = {name: before.get(name, time.time()) for name in values}
    con.execute("INSERT OR REPLACE INTO settings VALUES('stars',?)", (json.dumps(values),))
    con.execute("INSERT OR REPLACE INTO settings VALUES('star-since',?)", (json.dumps(since),))
    return values


def subscription(value):
    if not isinstance(value, dict):
        raise ValueError("The browser did not provide a push subscription.")
    endpoint = value.get("endpoint", "")
    if not isinstance(endpoint, str) or len(endpoint) > 1500:
        raise ValueError("Invalid push endpoint.")
    url = urlsplit(endpoint)
    # Only browser push providers are valid destinations; never fetch arbitrary URLs.
    host = url.hostname or ""
    allowed = host in ("fcm.googleapis.com", "updates.push.services.mozilla.com") or host.endswith(".push.apple.com")
    if (not allowed or url.scheme != "https" or url.port not in (None, 443) or
            url.username or url.password or url.fragment or not url.path.startswith("/")):
        raise ValueError("This browser's push provider is not supported.")
    keys = value.get("keys", {})
    if not isinstance(keys, dict):
        raise ValueError("Missing push encryption keys.")
    clean = {}
    for name, size in (("auth", 16), ("p256dh", 65)):
        text = keys.get(name, "")
        if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
            raise ValueError("Invalid push encryption keys.")
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        if len(raw) != size:
            raise ValueError("Invalid push encryption keys.")
        if name == "p256dh":
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        clean[name] = text
    return {"endpoint": endpoint, "keys": clean}


def ident(data):
    return sha256(data["endpoint"].encode()).hexdigest()


def manage(body):
    token = body.get("token")
    if not isinstance(token, str) or len(token) != 43:
        return None
    with closing(database()) as con:
        return con.execute("SELECT id,data,since FROM subscriptions WHERE token=?", (sha256(token.encode()).hexdigest(),)).fetchone()


def authorized(headers):
    # Reuse the controller's existing station password / verified tailnet identity.
    connection = http.client.HTTPConnection("localhost", timeout=5)
    connection.sock = socket.socket(socket.AF_UNIX)
    connection.sock.settimeout(5)
    try:
        connection.sock.connect(str(CONTROLLER))
        forwarded = {name: headers[name] for name in ("Origin", "X-Atlas-Owner", "X-Atlas-Public", "X-Bird-Atlas-Password") if headers.get(name)}
        connection.request("POST", "/api/microphones/authorize", body='{"id":"push"}',
                           headers={**forwarded, "Content-Type": "application/json"})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def recording_url(row):
    source, sep, clip = str(row[3]).rpartition("/")
    return "/?" + urlencode({"mic": source if sep else "primary", "date": row[2], "clip": clip}) + "#station/day"


def payload(row, species, test=False):
    return {"title": ("Test · " if test else "★ ") + species.get(row[1], [row[1]])[0],
            "body": "Bird Atlas recorded a starred bird. Tap to open this recording.",
            "url": recording_url(row), "tag": "bird-atlas-" + row[1], "icon": "/assets/norcar.png"}


def send(data, message):
    if not ORIGIN.startswith("https://") or ORIGIN == "https://atlas.example.invalid":
        raise ValueError("Configure this station's public HTTPS origin before enabling phone alerts.")
    # Fresh claims per destination; pywebpush fills the provider-specific audience.
    class DirectSession(requests.Session):
        def request(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().request(*args, **kwargs)
    with DirectSession() as session:
        session.trust_env = False
        return webpush(subscription_info=data, data=json.dumps(message),
                       vapid_private_key=str(ROOT / "vapid.pem"), vapid_claims={"sub": ORIGIN},
                       ttl=300, timeout=8, headers={"Urgency": "normal"}, requests_session=session)


def snapshot(day=None):
    query = "?date=" + day if day else ""
    with urlopen(Request("http://127.0.0.1:18767/api/microphones/all/day" + query,
                         headers={"Cache-Control": "no-cache"}), timeout=8) as response:
        return json.load(response)


def process(result, now=None):
    now = time.time() if now is None else now
    stars = set(config()["stars"] or [])
    if not stars:
        return
    with closing(database()) as con:
        subscribers = con.execute("SELECT id,data,since FROM subscriptions").fetchall()
        times = con.execute("SELECT value FROM settings WHERE key='star-since'").fetchone()
        starred_at = json.loads(times[0]) if times else {}
    # Newest recording wins within a burst, including simultaneous microphones.
    for row in sorted(result.get("rows", []), key=lambda r: r[0], reverse=True):
        if not row[4] or row[1] not in stars:
            continue
        epoch = (datetime.fromisoformat(row[2]).replace(tzinfo=ZONE) + timedelta(seconds=row[0])).timestamp()
        if not now - 300 <= epoch <= now + 10 or epoch < starred_at.get(row[1], 0):
            continue
        event = row[2] + "/" + str(row[3])
        for device, encoded, since in subscribers:
            if epoch < since:
                continue
            with closing(database()) as con, con:
                prior = con.execute("SELECT sent,attempts,retry FROM deliveries WHERE subscription=? AND event=?", (device, event)).fetchone()
                if prior and (prior[0] is not None or prior[1] >= 3 or prior[2] > now):
                    continue
                if con.execute("SELECT 1 FROM deliveries WHERE subscription=? AND species=? AND sent>? LIMIT 1", (device, row[1], now - COOLDOWN)).fetchone():
                    continue
                con.execute("INSERT OR IGNORE INTO deliveries(subscription,event,species,at) VALUES(?,?,?,?)", (device, event, row[1], epoch))
                con.execute("UPDATE deliveries SET attempts=attempts+1,retry=? WHERE subscription=? AND event=?", (now + 60, device, event))
            try:
                send(json.loads(encoded), payload(row, result["species"]))
            except WebPushException as error:
                if error.response is not None and error.response.status_code in (404, 410):
                    with closing(database()) as con, con:
                        con.execute("DELETE FROM subscriptions WHERE id=?", (device,))
                # Do not log endpoints, keys, payloads or provider responses.
                continue
            except (OSError, ValueError):
                continue
            with closing(database()) as con, con:
                con.execute("UPDATE deliveries SET sent=? WHERE subscription=? AND event=?", (now, device, event))
    with closing(database()) as con, con:
        con.execute("DELETE FROM deliveries WHERE at<?", (now - 86400 * 2,))


def monitor():
    while not STOP.is_set():
        try:
            with closing(database()) as con:
                active = con.execute("SELECT 1 FROM subscriptions LIMIT 1").fetchone()
            if active:
                result = snapshot()
                process(result)
                # Include the final few minutes of yesterday across midnight.
                if datetime.now(ZONE).hour == 0 and datetime.now(ZONE).minute < 5:
                    process(snapshot((datetime.now(ZONE).date() - timedelta(days=1)).isoformat()))
        except Exception as error:
            print("Push monitor retrying: " + type(error).__name__, flush=True)
        STOP.wait(15)


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def reply(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/api/push/config":
            return self.reply(404, {"error": "Page not found."})
        self.reply(200, config())

    def do_POST(self):
        try:
            if self.path not in ("/api/push/subscribe", "/api/push/unsubscribe", "/api/push/stars", "/api/push/test", "/api/push/status"):
                return self.reply(404, {"error": "Page not found."})
            size = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 65536:
                raise ValueError("Expected a small JSON notification request.")
            # Drain a valid bounded request before closing an early rejection.
            # Otherwise the local HTTP client/proxy may still be sending its
            # body when HTTP/1.0 closes the socket, causing a broken pipe.
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("Incomplete JSON notification request.")
            if self.path in ("/api/push/subscribe", "/api/push/test") and (not ORIGIN.startswith("https://") or ORIGIN == "https://atlas.example.invalid"):
                return self.reply(503, {"error": "Configure this station's public HTTPS origin before enabling phone alerts."})
            if self.headers.get("X-Atlas-Owner") != "1" and self.headers.get("Origin") != ORIGIN:
                return self.reply(403, {"error": "Open Bird Atlas to change notifications."})
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Invalid notification request.")
            with LOCK:
                device = manage(body)
                if self.path.endswith("/status"):
                    current = body.get("subscription")
                    enrolled = bool(device) and (current is None or device[0] == ident(subscription(current)))
                    return self.reply(200, {"subscribed": enrolled})
                if not device:
                    status = authorized(self.headers)
                    if status != 200:
                        return self.reply(status, {"error": "The station settings password is required."})
                with closing(database()) as con, con:
                    if self.path.endswith("/stars"):
                        values = body.get("stars")
                        if "species" in body:
                            name = star_list([body["species"]])[0]
                            if type(body.get("starred")) is not bool:
                                raise ValueError("Choose a star state.")
                            current = config()["stars"]
                            changed = set(current if current is not None else star_list(values))
                            if body["starred"]:
                                changed.add(name)
                            else:
                                changed.discard(name)
                            values = list(changed)
                        values = save_stars(con, values)
                        return self.reply(200, {"stars": values})
                    if self.path.endswith("/unsubscribe"):
                        if device:
                            con.execute("DELETE FROM subscriptions WHERE id=?", (device[0],))
                        return self.reply(200, {"subscribed": False})
                    if self.path.endswith("/subscribe"):
                        data = subscription(body.get("subscription"))
                        identity = ident(data)
                        existing = con.execute("SELECT token FROM subscriptions WHERE id=?", (identity,)).fetchone()
                        # Existing endpoint owners must authenticate before rotating its token.
                        if existing and (not device or device[0] != identity):
                            status = authorized(self.headers)
                            if status != 200:
                                return self.reply(status, {"error": "The station settings password is required."})
                        if not existing and con.execute("SELECT count(*) FROM subscriptions").fetchone()[0] >= 32:
                            raise ValueError("The station has reached its 32-device notification limit.")
                        token = secrets.token_urlsafe(32)
                        con.execute("INSERT INTO subscriptions VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,token=excluded.token",
                                    (identity, json.dumps(data), sha256(token.encode()).hexdigest(), time.time()))
                        if config()["stars"] is None:
                            save_stars(con, body.get("stars", []))
                        return self.reply(200, {"subscribed": True, "token": token})
                if self.path.endswith("/test"):
                    if not device:
                        raise ValueError("Enable notifications on this device first.")
                    result = snapshot()
                    row = next((r for r in result.get("rows", []) if r[4]), None)
                    message = payload(row, result["species"], True) if row else {
                        "title": "Bird Atlas test", "body": "Notifications are ready. Star a bird to receive its recordings.",
                        "url": "/#station/day", "tag": "bird-atlas-test"}
                    try:
                        send(json.loads(device[1]), message)
                    except WebPushException as error:
                        if error.response is not None and error.response.status_code in (404, 410):
                            with closing(database()) as con, con:
                                con.execute("DELETE FROM subscriptions WHERE id=?", (device[0],))
                            return self.reply(410, {"error": "This subscription expired. Enable notifications again."})
                        raise
                    return self.reply(200, {"sent": True})
        except (ValueError, TypeError, OverflowError):
            self.reply(400, {"error": "Invalid notification settings. Refresh Bird Atlas and try again."})
        except (OSError, http.client.HTTPException, sqlite3.Error, WebPushException):
            self.reply(503, {"error": "Notifications are temporarily unavailable. Try again shortly."})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    os.umask(0o077)
    KEY = initialize()
    path = ROOT / "control.sock"
    path.unlink(missing_ok=True)
    def stop(*_):
        STOP.set()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        with Server(str(path), Handler) as server:
            threading.Thread(target=monitor, daemon=True).start()
            server.serve_forever()
    finally:
        STOP.set()
        path.unlink(missing_ok=True)
