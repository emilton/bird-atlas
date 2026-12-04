"""Index only cross-microphone bird calls, in an existing secondary recorder database."""
from contextlib import closing, ExitStack
import sqlite3
import threading

from inputs import BASE, PRIMARY
from station_activity import BIRDS

SECONDS = 5
lock = threading.Lock()


def database(root):
    return root / "observations.db"


def store_path():
    try:
        ident = (BASE / ".match-store").read_text().strip()
        path = database(BASE / ident / "data")
        return path if path.is_file() else None
    except FileNotFoundError:
        return None


def connect(path, mode):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=2)


def refresh(roots):
    """Called only while multiple recorders run. Look up neighboring calls only for new IDs."""
    if len(roots) < 2:
        return
    with lock, ExitStack() as stack:
        streams = {}
        for ident, root in roots.items():
            path = database(root)
            if not path.is_file():
                continue
            con = stack.enter_context(closing(connect(path, "ro")))
            con.execute("BEGIN")
            newest = con.execute("SELECT max(id) FROM detections").fetchone()[0]
            if newest is not None:
                streams[ident] = (con, newest)
        if len(streams) < 2:
            return
        store = store_path()
        if store is None:
            owner = next(k for k in streams if k != PRIMARY)
            store = database(roots[owner])
        db = stack.enter_context(closing(connect(store, "rw")))
        initialized = db.execute("SELECT 1 FROM sqlite_master WHERE name='atlas_match_progress'").fetchone()
        if not initialized:
            db.executescript("""
                BEGIN;
                CREATE TABLE IF NOT EXISTS atlas_match_members(station TEXT, detection INTEGER, cluster TEXT, epoch INTEGER,
                    species TEXT, confidence REAL, winner INTEGER, PRIMARY KEY(station,detection));
                CREATE INDEX IF NOT EXISTS atlas_match_cluster ON atlas_match_members(cluster);
                CREATE INDEX IF NOT EXISTS atlas_match_hidden ON atlas_match_members(station,epoch) WHERE winner=0;
                CREATE TABLE IF NOT EXISTS atlas_match_progress(station TEXT PRIMARY KEY, last_id INTEGER);
                COMMIT;
            """)
        marker = BASE / ".match-store"
        if not marker.exists():
            temp = marker.with_suffix(".tmp")
            temp.write_text(store.parent.parent.name)
            temp.replace(marker)

        progress = dict(db.execute("SELECT station,last_id FROM atlas_match_progress"))
        if all(progress.get(k) == high for k, (_, high) in streams.items()):
            return
        with db:
            for ident, (con, newest) in streams.items():
                if progress.get(ident) == newest:
                    continue
                # Skip pre-installation history outside any other microphone's recording dates.
                spans = [other.execute("SELECT (SELECT min(detected_at) FROM detections),(SELECT max(detected_at) FROM detections)").fetchone()
                         for k, (other, _) in streams.items() if k != ident]
                lo = min(s[0] for s in spans) - SECONDS
                hi = max(s[1] for s in spans) + SECONDS
                rows = con.execute("SELECT d.id,d.detected_at,l.scientific_name,d.confidence " + BIRDS +
                                   " AND d.id>? AND d.detected_at BETWEEN ? AND ? ORDER BY d.id",
                                   (progress.get(ident, 0), lo, hi))
                for det, epoch, species, confidence in rows:
                    add(db, streams, ident, det, epoch, species, confidence)
                db.execute("INSERT OR REPLACE INTO atlas_match_progress VALUES(?,?)", (ident, newest))


def add(db, streams, ident, det, epoch, species, confidence):
    member = db.execute("SELECT cluster FROM atlas_match_members WHERE station=? AND detection=?", (ident, det)).fetchone()
    if member:
        return
    candidates = []
    for other, (con, _) in streams.items():
        if other == ident:
            continue
        rows = con.execute("SELECT d.id,d.detected_at,d.confidence " + BIRDS +
                           " AND d.detected_at BETWEEN ? AND ? AND l.scientific_name=?",
                           (epoch - SECONDS, epoch + SECONDS, species))
        candidates.extend((abs(at - epoch), at, other, row, score) for row, at, score in rows)
    for _, at, other, row, score in sorted(candidates):
        prior = db.execute("SELECT cluster FROM atlas_match_members WHERE station=? AND detection=?", (other, row)).fetchone()
        cluster = prior[0] if prior else f"{other}/{row}"
        members = list(db.execute("SELECT station,detection,epoch,confidence FROM atlas_match_members WHERE cluster=?", (cluster,)))
        if any(station == ident or abs(t - epoch) > SECONDS for station, _, t, _ in members):
            continue
        if not members:
            members.append((other, row, at, score))
        members.append((ident, det, epoch, confidence))
        # A call uses the strongest report, with earliest time and source as stable tie breakers.
        best = min(members, key=lambda m: (-(m[3] or 0), m[2], m[0], m[1]))
        db.executemany("INSERT OR REPLACE INTO atlas_match_members VALUES(?,?,?,?,?,?,?)",
                       [(s, d, cluster, t, species, c, int((s,d) == best[:2])) for s,d,t,c in members])
        break
