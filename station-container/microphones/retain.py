"""Run the station's clip policy only against monitored inputs with existing data."""
import sqlite3
import sys
import time

from activity import root_for
from inputs import load
from retention import expire_calls, INTERVAL

while True:
    for ident, settings in load().items():
        if not settings["enabled"]:
            continue
        root = root_for(ident)
        db = root / "observations.db"
        if db.is_file():
            try:
                count = expire_calls(db, root / "clips")
                if count:
                    print(f"{ident}: expired {count} clips", flush=True)
            except (OSError, ValueError, sqlite3.Error) as error:
                print(f"{ident}: retention deferred: {error}", file=sys.stderr, flush=True)
    time.sleep(INTERVAL)
