"""Prepare the field recorder's SQLite store and record orderly systemd stops."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import wave

from retention import clip_path


def check_recent_clips(conn, clips):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(detections)")}
    if not {"id", "clip_name"} <= columns:
        return []
    problems = []
    rows = conn.execute("SELECT id, clip_name FROM detections WHERE clip_name <> '' ORDER BY id DESC LIMIT 8")
    for ident, name in rows:
        try:
            path = clip_path(clips.resolve(), name)
            if path.suffix.lower() == ".wav":
                with wave.open(str(path), "rb") as audio:
                    if not audio.getnframes():
                        raise ValueError("empty WAV")
                    audio.setpos(audio.getnframes() - 1)
                    if len(audio.readframes(1)) != audio.getnchannels() * audio.getsampwidth():
                        raise ValueError("truncated final WAV frame")
            elif not path.is_file() or not path.stat().st_size:
                raise ValueError("missing or empty recording")
        except (EOFError, OSError, ValueError, wave.Error) as error:
            problems.append({"id": ident, "clip": name, "error": str(error) or type(error).__name__})
    return problems


def save_state(path, state):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            json.dump(state, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def transition(action, database, invocation, clips=None):
    marker = database.with_name("." + database.name + ".recorder-state")
    try:
        state = json.loads(marker.read_text())
        if not isinstance(state, dict) or state.get("status") not in ("running", "clean"):
            raise ValueError("unknown recorder state")
    except FileNotFoundError:
        state = {}
    except ValueError:
        # An unreadable marker cannot certify a clean stop.
        state = {"status": "unknown", "had_database": True}

    if action == "stopped" and (state.get("status"), state.get("invocation")) != ("running", invocation):
        return
    present = database.exists() and database.stat().st_size > 0
    if not present and (state.get("had_database") or any(
            Path(str(database) + suffix).exists() for suffix in ("-wal", "-journal"))):
        raise ValueError(f"Expected an existing database at {database}. Check the data volume.")
    if action == "stopped" and not present:
        return  # Keep the running marker until a recorder has initialized the store.

    checked = False
    problems = []
    if present:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)) as conn:
            if action == "prepare" and state.get("status") != "clean":
                result = conn.execute("PRAGMA quick_check(1)").fetchall()
                if result != [("ok",)]:
                    raise ValueError(f"SQLite quick_check failed for {database}: {result}")
                checked = True
                print(f"SQLite recovery check passed for {database}.")
                problems = check_recent_clips(conn, clips or database.parent / "clips")
                if problems:
                    print("Recent recording recovery errors: " + json.dumps(problems), file=sys.stderr)
            elif action == "stopped":
                busy, pages, copied = conn.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
                if busy or copied != pages:
                    print("SQLite readers still hold the WAL. Recovery check scheduled for next start.")
                    return

    status = "clean" if action == "stopped" else "running"
    save_state(marker, dict(status=status, invocation=invocation, had_database=present,
                            last_clip_errors=problems if checked else state.get("last_clip_errors", [])))
    print(f"Recorder state {status} for {database}.")
    return {"status": status, "previous": state.get("status"), "checked_existing_database": checked,
            "clip_errors": problems}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "stopped"))
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    if args.action == "stopped" and (os.environ.get("SERVICE_RESULT") != "success"
            or os.environ.get("EXIT_CODE") != "exited" or os.environ.get("EXIT_STATUS") != "0"):
        return  # Includes hardware-condition skips, failed starts and forced termination.
    import yaml
    config = yaml.safe_load(args.config.read_text())
    settings = config["output"]["sqlite"]
    if settings.get("enabled", True):
        export = config.get("realtime", {}).get("audio", {}).get("export", {}).get("path")
        transition(args.action, Path(settings["path"]).expanduser(), os.environ["INVOCATION_ID"],
                   Path(export).expanduser() if export else None)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        sys.exit(f"Recorder storage: {error}")
