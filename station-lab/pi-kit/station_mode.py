"""Persist the station's resource mode independently of its detector profile."""
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile


class ModeChanged(ValueError):
    pass


def profile_location():
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "bird-atlas/station-mode.json"


def location():
    return Path(os.environ["BIRD_ATLAS_STATION_MODE"]) if os.environ.get("BIRD_ATLAS_STATION_MODE") else profile_location()


def read():
    try:
        return validate(json.loads(location().read_text()))
    except FileNotFoundError:
        # A container may read an existing profile while keeping new mode saves
        # in its writable controller state instead of the read-only profile.
        previous = profile_location()
        if location() != previous and previous.is_file():
            return validate(json.loads(previous.read_text()))
        return {"embedded": os.environ.get("BIRD_ATLAS_EMBEDDED") == "1", "microphone": "primary"}


def validate(value):
    if (not isinstance(value, dict) or set(value) != {"embedded", "microphone"}
            or type(value["embedded"]) is not bool or not isinstance(value["microphone"], str)
            or not re.fullmatch(r"primary|[a-f0-9]{16}", value["microphone"])):
        raise ValueError("Choose embedded mode and one station microphone.")
    return dict(value)


def revision(value):
    return '"' + sha256(json.dumps(value, sort_keys=True).encode()).hexdigest() + '"'


def write(value, expected=None, microphones=("primary",)):
    value = validate(value)
    if value["microphone"] not in microphones:
        raise ValueError("Choose a saved microphone for embedded mode.")
    dest = location()
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with dest.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if expected is not None and expected != revision(read()):
            raise ModeChanged("Station mode changed in another window. Reload before saving.")
        with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", delete=False) as out:
            try:
                json.dump(value, out)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
                os.replace(out.name, dest)
            finally:
                Path(out.name).unlink(missing_ok=True)
    return value
