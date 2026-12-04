"""Private home-server microphone settings, listening sessions, and activity views."""
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socketserver
import sqlite3
import subprocess
import sys
from urllib.request import urlopen
import threading
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from inputs import BASE, PRIMARY, discover, display_devices, load, reconcile, save, stop_worker, workers
from activity import query, root_for
import matches
import playback
import station_mode
import detector_settings
from browsing_priority import BrowsingPriority
from station_activity import revision, serve_audio, recording_options, recording_transform, read_clip
from datetime import datetime
from hashlib import blake2s

LOCK = threading.RLock()
listener_released = threading.Condition(LOCK)
held = {}
tickets = {}
wake = threading.Event()
PREFIX_URL = "/api/microphones"
SOCKET = BASE / "control.sock"
closing = threading.Event()
BROWSING = BrowsingPriority(BASE / "portal-presence.json")
live_players = set()


class Conflict(ValueError):
    pass


def public_authorization(headers):
    """Reuse the station password for controls forwarded by the online proxy."""
    if headers.get("X-Atlas-Public") != "1" or headers.get("Origin") != detector_settings.DASHBOARD:
        return 403, "This address is not authorized to change station settings."
    try:
        salt_hex, digest_hex = detector_settings.location().with_name("settings-password.scrypt").read_text().strip().split(":")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if len(salt) != 16 or len(expected) != 32 or not hasattr(hashlib, "scrypt"):
            raise ValueError("Invalid station verifier")
    except (OSError, ValueError):
        return 503, "Station password authentication is unavailable."
    try:
        supplied = base64.b64decode(headers.get("X-Bird-Atlas-Password", ""), validate=True)
    except ValueError:
        supplied = b""
    if not (0 < len(supplied) <= 256 and hmac.compare_digest(expected, hashlib.scrypt(
            supplied, salt=salt, n=16384, r=8, p=1, dklen=32))):
        return 401, "The settings password is required."
    return None


def catalog(details=False):
    configured = load()
    mode = station_mode.read()
    browsing_paused = mode["embedded"] and BROWSING.leases.read()["paused"]
    if not details:
        return [{"id": k, "name": s["name"], "enabled": s["enabled"],
                 "browsing_paused": bool(s["enabled"] and browsing_paused),
                 "running": k in workers and workers[k]["process"].poll() is None}
                for k, s in configured.items() if not mode["embedded"] or k == mode["microphone"]]
    devices = display_devices(discover())

    result = []
    for ident in dict.fromkeys([*configured, *devices]):
        device = devices.get(ident, {})
        station = configured.get(ident)
        connected = ident == PRIMARY or bool(device)
        worker = workers.get(ident)
        if ident in held:
            state = "Live feed"
        elif not connected:
            state = "Disconnected"
        elif not station or not station["enabled"]:
            state = "Paused" if station else "Available"
        elif worker and worker["process"].poll() is None:
            try:
                with urlopen(f"http://127.0.0.1:{worker['port']}/api/v2/health/audio", timeout=1.5) as r:
                    health = json.load(r)
                sources = health.get("sources") or []
                state = "Monitoring" if any(str(s.get("state", "")).lower() in ("healthy", "running", "active") for s in sources) else "Checking audio"
            except (OSError, ValueError):
                state = "Starting recorder"
        else:
            state = "Waiting for recorder"
        restricted = mode["embedded"] and ident != mode["microphone"]
        if browsing_paused:
            state = "Paused for browsing"
        if restricted:
            state = "Disabled in embedded mode"
        result.append(dict(id=ident, saved=station, name=station["name"] if station else device["label"],
                           alternative=bool(device.get("alternative") and not station),
                           restricted=restricted,
                           browsing_paused=bool(browsing_paused and not restricted),
                           connected=connected, state=state, enabled=bool(station and station["enabled"]),
                           detail="Camera audio stream" if ident == PRIMARY else device.get("detail", "Saved input"),
                           database="observations.db" if ident == PRIMARY else
                           (ident + "/data/observations.db" if (BASE / ident / "data/observations.db").is_file()
                            else None)))
    return result


def change(body):
    ident, name, enabled = body.get("id"), body.get("name"), body.get("enabled")
    config, devices = load(), discover()
    mode = station_mode.read()
    if mode["embedded"] and enabled and ident != mode["microphone"]:
        raise Conflict("Embedded mode allows one microphone. Choose it in Audio settings.")
    if ident not in config and ident not in devices:
        raise ValueError("Reconnect the microphone and refresh the input list.")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable() or type(enabled) is not bool:
        raise ValueError("Enter a display name of 1–64 characters and select a monitoring state.")
    name = name.strip()
    if any(s["name"].casefold() == name.casefold() for k, s in config.items() if k != ident) or name.casefold() == "all":
        raise ValueError("Choose a distinct microphone name.")
    if config.get(ident) != body.get("before"):
        raise Conflict("The microphone changed in another window. Refresh the input list.")
    config[ident] = {"name": name, "enabled": enabled}
    save(config)
    wake.set()


def maintain():
    profile_stamp, profile = None, None
    previous_mode = None
    previous = {}
    while not closing.is_set():
        try:
            with LOCK:
                config = load()
                try:
                    current_stamp = detector_settings.location().stat().st_mtime_ns
                except FileNotFoundError:
                    current_stamp = 0
                if current_stamp != profile_stamp:
                    saved = detector_settings.read()
                    if profile is not None and saved != profile:
                        for ident in list(workers):
                            stop_worker(ident)
                    profile_stamp, profile = current_stamp, saved
                usb_enabled = any(k != PRIMARY and s["enabled"] for k, s in config.items())
                mode = station_mode.read()
                playback.set_enabled(not mode["embedded"])
                if previous_mode is not None and mode != previous_mode:
                    for ident in list(workers):
                        stop_worker(ident)
                previous_mode = mode
                paused = BROWSING.paused(mode["embedded"])
                reconcile(config, discover() if usb_enabled else {}, held, profile, mode, paused=paused)
                active = {k: root_for(k) for k, w in workers.items() if w["process"].poll() is None}
            if len(active) > 1 or len(previous) > 1:
                # Finish the last overlapping interval before entering single-input mode.
                matches.refresh({**previous, **active})
            previous = active
        except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
            print(f"Recorder maintenance: {error}", file=sys.stderr, flush=True)
        wake.wait(1 if BROWSING.owned else 15)
        wake.clear()


def ticket(ident, replace=False):
    mode = station_mode.read()
    if mode["embedded"] and BROWSING.leases.read()["paused"]:
        raise Conflict("Live microphone monitoring is paused while browsing in embedded mode.")
    if mode["embedded"] and ident != mode["microphone"]:
        raise Conflict("Embedded mode allows the selected microphone only.")
    if ident != PRIMARY and ident not in discover():
        raise ValueError("Reconnect the microphone and refresh the input list.")
    if ident in held:
        if not replace:
            raise Conflict("This microphone already has a listener. Choose Restart live feed to listen here.")
        held[ident][1].set()
        if not listener_released.wait_for(lambda: ident not in held, timeout=15):
            raise Conflict("The previous live feed is closing. Try Restart live feed again.")
    now = time.monotonic()
    for key in list(tickets):
        if tickets[key][1] < now or (replace and tickets[key][0] == ident):
            del tickets[key]
    token = secrets.token_urlsafe(24)
    tickets[token] = (ident, now + 45)
    return token


@contextmanager
def capture(token, pcm):
    with LOCK:
        if station_mode.read()["embedded"] and BROWSING.leases.read()["paused"]:
            raise Conflict("Live microphone monitoring is paused while browsing in embedded mode.")
        grant = tickets.pop(token, None)
        if not grant or time.monotonic() > grant[1]:
            raise ValueError("The live feed link expired. Press Live feed again.")
        ident = grant[0]
        device = discover().get(ident)
        if not device and ident != PRIMARY:
            raise ValueError("Microphone disconnected.")
        if ident in held:
            raise Conflict("This microphone already has a live listener.")
        stopped = threading.Event()
        held[ident] = (token, stopped)
    player = None
    try:
        if device:
            with LOCK:
                stop_worker(ident)
            source = ["-f", "alsa", "-i", device["capture"]]
        else:
            url = Path("/inputs/camera-url").read_text().strip()
            transport = ["-rtsp_transport", "tcp"] if url.startswith(("rtsp:", "rtsps:")) else []
            source = [*transport, "-i", url]
        encoding = ["-c:a", "pcm_s16be", "-f", "s16be"] if pcm else ["-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"]
        args = ["ffmpeg", "-nostdin", "-loglevel", "error", *source, "-map", "0:a:0", "-vn", "-ac", "1",
                "-ar", "24000", *encoding, "-flush_packets", "1", "pipe:1"]
        with LOCK:
            if stopped.is_set():
                raise Conflict("The live microphone was paused.")
            player = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            live_players.add(player)
        yield stopped, player.stdout
    finally:
        try:
            if player:
                player.stdout.close()
                if player.poll() is None:
                    player.terminate()
                    try:
                        player.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        player.kill()
                        player.wait()
        finally:
            with LOCK:
                live_players.discard(player)
                held.pop(ident, None)
                listener_released.notify_all()
                wake.set()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def address_string(self):
        return "private gateway"

    def log_request(self, *args):
        pass  # The stream URL includes a single-use listening ticket.

    def json(self, code, data, etag=None):
        body = json.dumps(data, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Cache-Control", "private, no-cache" if etag else "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        if self.path == PREFIX_URL + "/presence":
            return self.presence()
        # nginx verifies the owner's Tailscale identity and browser Origin before
        # setting this header. The owner's Unix socket is the only upstream listener.
        if self.headers.get("X-Atlas-Owner") != "1":
            denied = public_authorization(self.headers)
            if denied:
                return self.json(denied[0], {"error": denied[1]})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 2048:
                raise ValueError("Expected a small JSON settings request.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or not isinstance(body.get("id"), str):
                raise ValueError("Choose a microphone.")
            with LOCK:
                if self.path == PREFIX_URL + "/authorize":
                    return self.json(200, {"authorized": True})
                if self.path == PREFIX_URL + "/settings":
                    if body["id"] == "station-mode":
                        mode = station_mode.write(body.get("mode"), self.headers.get("If-Match"), load())
                        BROWSING.clear()
                        playback.set_enabled(not mode["embedded"])
                        # Release other live captures, and stop every old worker
                        # before acknowledging a newly restricted mode.
                        if mode["embedded"]:
                            tickets.clear()
                            for _, stopped in held.values():
                                stopped.set()
                            for ident in list(workers):
                                stop_worker(ident)
                        wake.set()
                        return self.json(200, mode, station_mode.revision(mode))
                    change(body)
                    return self.json(200, {"saved": True})
                if self.path == PREFIX_URL + "/stop":
                    token = body.get("token")
                    active = held.get(body["id"])
                    if isinstance(token, str):
                        tickets.pop(token, None)
                        if active and secrets.compare_digest(active[0], token):
                            active[1].set()
                    return self.json(200, {"stopped": True})
                if self.path == PREFIX_URL + "/listen":
                    token = ticket(body["id"], replace=body.get("replace") is True)
                    return self.json(200, {"url": PREFIX_URL + "/live/" + token})
            self.send_error(404)
        except station_mode.ModeChanged as e:
            self.json(412, {"error": str(e)})
        except Conflict as e:
            self.json(409, {"error": str(e)})
        except (TypeError, ValueError) as e:
            self.json(400, {"error": str(e)})
        except (OSError, RuntimeError, subprocess.SubprocessError):
            self.json(503, {"error": "The microphone controls are unavailable."})

    def presence(self):
        # Browsing priority is automatic, bounded, and cannot change settings.
        public = self.headers.get("X-Atlas-Public") == "1" and self.headers.get("Origin") == detector_settings.DASHBOARD
        if self.headers.get("X-Atlas-Owner") != "1" and not public:
            return self.json(403, {"error": "Use this station's website."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 256:
                raise ValueError("Expected a small browsing interaction request.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or set(body) != {"session", "active"}:
                raise ValueError("Expected a tab session and interaction state.")
            with LOCK:
                mode = station_mode.read()
                status = BROWSING.leases.change(body["session"], body["active"], mode["embedded"])
                if status["paused"]:
                    tickets.clear()
                    for _, stopped in held.values():
                        stopped.set()
                    for player in tuple(live_players):
                        if player.poll() is None:
                            player.terminate()
                wake.set()
            return self.json(200, status)
        except OverflowError as error:
            return self.json(429, {"error": str(error)})
        except (ValueError, TypeError) as error:
            return self.json(400, {"error": str(error)})
        except OSError:
            return self.json(503, {"error": "Browsing priority is unavailable."})

    def stream(self, token):
        pcm = self.headers.get("Accept", "").lower() == "audio/l16"
        with capture(token, pcm) as (stopped, stream):
            if not select.select([stream], [], [], 15)[0] or not (chunk := stream.read(4096)):
                raise RuntimeError("No audio received")
            self.send_response(200)
            self.send_header("Content-Type", "audio/L16; rate=24000; channels=1" if pcm else "audio/mpeg")
            self.send_header("Vary", "Accept")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            while chunk and not stopped.is_set():
                self.wfile.write(chunk)
                if not select.select([stream], [], [], 10)[0]:
                    break
                chunk = stream.read(4096)

    def do_HEAD(self):
        if "/recordings/" not in urlsplit(self.path).path:
            return self.send_error(405)
        self.do_GET()

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            if url.path == PREFIX_URL + "/settings" and url.query == "station-mode=1":
                mode = station_mode.read()
                return self.json(200, mode, station_mode.revision(mode))
            if url.path in (PREFIX_URL + "/stations", PREFIX_URL + "/settings"):
                with LOCK:
                    items = catalog(url.path.endswith("/settings"))
                return self.json(200, items)
            live = re.fullmatch(PREFIX_URL + r"/live/([A-Za-z0-9_-]{32})", url.path)
            if live:
                return self.stream(live[1])
            clip = re.fullmatch(PREFIX_URL + r"/(primary|[a-f0-9]{16})/clips/([0-9]{1,18})", url.path)
            if clip:
                config = load()
                ident = clip[1]
                if ident not in config:
                    return self.send_error(404)
                if url.query:
                    return self.json(400, {"error": "Clip metadata does not take query parameters."})
                root = root_for(ident)
                zone = ZoneInfo(os.getenv("TZ", "America/Chicago"))
                result = read_clip(int(clip[2]), root / "observations.db", root / "clips", zone,
                                   source=ident, microphone_name=config[ident]["name"])
                return self.json(200, result) if result is not None else self.send_error(404)
            match = re.fullmatch(PREFIX_URL + r"/(primary|all|[a-f0-9]{16})/(day|register|calls|recordings/(\d{1,18}))", url.path)
            config = load()
            if not match or (match[1] != "all" and match[1] not in config):
                return self.send_error(404)
            ident, view, clip = match.groups()
            if clip:
                if ident == "all":
                    return self.send_error(404)
                enhanced, spectrum, download = recording_options(url.query)
                root = root_for(ident)
                if (enhanced or spectrum) and station_mode.read()["embedded"]:
                    return self.json(409, {"error": "Enhanced playback and web spectrograms are disabled in embedded mode."})
                transform = recording_transform(enhanced, spectrum)
                return serve_audio(self, int(clip), root / "observations.db", root / "clips",
                                   self.command == "HEAD", transform=transform, download=download)
            params = {k: v[-1] for k, v in parse_qs(url.query, max_num_fields=4).items() if k in ("date","from","to","species")}
            mode = station_mode.read()
            ids = ([mode["microphone"]] if mode["embedded"] else list(config)) if ident == "all" else [ident]
            if len(ids) > 1:
                with LOCK:
                    active = {k: root_for(k) for k, w in workers.items() if w["process"].poll() is None}
                if len(active) > 1:
                    matches.refresh(active)
            now = datetime.now().astimezone()
            paths = [root_for(k) / "observations.db" for k in ids]
            if len(ids) > 1:
                store = matches.store_path()
                if store and store not in paths:
                    paths.append(store)
            tag = '"' + blake2s("".join(revision(p, url, now) for p in paths).encode(), digest_size=12).hexdigest() + '"'
            if self.headers.get("If-None-Match") == tag:
                self.send_response(304)
                self.send_header("ETag", tag)
                self.send_header("Cache-Control", "private, no-cache")
                self.end_headers()
                return
            with matches.lock if len(ids) > 1 else nullcontext():
                result = query(ids, view, params)
            self.json(200, result, tag)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except playback.PlaybackBusy:
            self.send_response(503)
            self.send_header("Retry-After", "2")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        except Conflict as e:
            self.json(409, {"error": str(e)})
        except (ValueError, OverflowError) as e:
            self.json(400, {"error": str(e)})
        except (OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
            self.json(503, {"error": "The recorder or live audio is unavailable."})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    def shutdown(*_):
        closing.set()
        wake.set()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        with Server(str(SOCKET), Handler) as server:
            threading.Thread(target=maintain, daemon=True).start()
            server.serve_forever()
    finally:
        closing.set()
        with LOCK:
            for ident in list(workers):
                stop_worker(ident)
        SOCKET.unlink(missing_ok=True)
