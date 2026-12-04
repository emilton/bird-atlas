"""Bounded, boot-scoped interaction leases shared by the Pi USB and WLAN apps."""
import fcntl
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

LEASE_SECONDS = 60
MAX_CLIENTS = 64
SESSION = re.compile(r"[a-f0-9]{32}")


def default_embedded(page):
    """Read the body build flag, never a presence-script data attribute."""
    body = re.search(rb'<body\b[^>]*>', page, re.I)
    return bool(body and re.search(rb'\sdata-embedded(?=\s|=|>)', body[0], re.I))


def boot_id():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def state_path(uid=None):
    return Path('/run/user') / str(os.getuid() if uid is None else uid) / 'bird-atlas/portal-presence.json'


class Leases:
    def __init__(self, path=None, *, clock=time.monotonic, boot=boot_id):
        self.path = Path(path) if path is not None else state_path()
        self.clock, self.boot = clock, boot

    def load(self, now):
        try:
            with self.path.open() as stream:
                raw = stream.read(16385)
            if len(raw) > 16384:
                return {}
            value = json.loads(raw)
            if value.get('boot') != self.boot() or not isinstance(value.get('sessions'), dict):
                return {}
            return dict(list({key: deadline for key, deadline in value['sessions'].items()
                    if isinstance(key, str) and SESSION.fullmatch(key) and type(deadline) in (int, float)
                    and math.isfinite(deadline) and now < deadline <= now + LEASE_SECONDS + .01}.items())[:MAX_CLIENTS])
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    @staticmethod
    def summary(sessions, now, enabled=True):
        return {'embedded': enabled, 'paused': enabled and bool(sessions),
                'active_clients': len(sessions), 'remaining_s': max(0, max(sessions.values(), default=now) - now),
                'lease_s': LEASE_SECONDS}

    def read(self):
        now = self.clock()
        if not self.path.is_file():
            return self.summary({}, now)
        # The independent controller reads only; it does not create user state.
        try:
            with self.path.with_suffix('.lock').open('r') as lock:
                fcntl.flock(lock, fcntl.LOCK_SH)
                return self.summary(self.load(now), now)
        except OSError:
            return self.summary({}, now)

    def change(self, session, active, enabled):
        if not isinstance(session, str) or not SESSION.fullmatch(session) or type(active) is not bool:
            raise ValueError('Expected a tab session and interaction state.')
        now = self.clock()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            sessions = self.load(now) if enabled else {}
            if active and enabled:
                if session not in sessions and len(sessions) >= MAX_CLIENTS:
                    raise OverflowError('Too many active portal tabs. Try again shortly.')
                sessions[session] = now + LEASE_SECONDS
            else:
                sessions.pop(session, None)
            with tempfile.NamedTemporaryFile(mode='w', dir=self.path.parent, delete=False) as out:
                try:
                    json.dump({'boot': self.boot(), 'sessions': sessions}, out, allow_nan=False)
                    out.write('\n'); out.flush()
                    os.chmod(out.name, 0o600)
                    os.replace(out.name, self.path)
                finally:
                    Path(out.name).unlink(missing_ok=True)
            return self.summary(sessions, now, enabled)


def serve(handler):
    """Only explicit same-origin interaction POSTs affect priority; GETs never do."""
    if not handler.local_host() or handler.headers.get('Origin') != 'http://' + handler.headers.get('Host', ''):
        return handler.send_error(403)
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if handler.headers.get_content_type() != 'application/json' or not 0 < size <= 256:
            raise ValueError('Expected a small portal interaction request.')
        data = json.loads(handler.rfile.read(size))
        if not isinstance(data, dict) or set(data) != {'session', 'active'}:
            raise ValueError('Expected a tab session and interaction state.')
        import station_mode
        result = Leases().change(data['session'], data['active'], station_mode.read()['embedded'])
        return handler.send(200, 'application/json', json.dumps(result).encode())
    except OverflowError as error:
        return handler.send(429, 'application/json', json.dumps({'error': str(error)}).encode())
    except (ValueError, TypeError) as error:
        return handler.send(400, 'application/json', json.dumps({'error': str(error)}).encode())
    except OSError:
        return handler.send(503, 'application/json', b'{"error":"Portal priority is unavailable."}')
