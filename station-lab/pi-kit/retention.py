"""Keep the five highest-confidence recorded calls per bird in a BirdNET-Go v2 station."""
import argparse
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import stat
import time

KEEP = 5
GRACE = 72 * 3600
INTERVAL = 300

# A physical clip can be referenced by several detections or models.
# Keep it if any one reference needs it. Use the unrounded detector score.
RECORDINGS = """
SELECT d.id, d.clip_name, d.detected_at, l.scientific_name,
       lt.name = 'species' AND (tc.name = 'Aves' OR tc.name IS NULL) AS is_bird,
       EXISTS (SELECT 1 FROM detection_locks dl WHERE dl.detection_id = d.id) AS locked
FROM detections d
LEFT JOIN labels l ON l.id = d.label_id
LEFT JOIN label_types lt ON lt.id = l.label_type_id
LEFT JOIN taxonomic_classes tc ON tc.id = l.taxonomic_class_id
WHERE d.clip_name IS NOT NULL AND d.clip_name != ''
ORDER BY d.confidence DESC, d.detected_at DESC, d.id DESC
"""


def clip_path(root, name):
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Clip path is outside the export layout: {name!r}")
    path = root / relative
    if path.resolve() != path:
        raise ValueError(f"Unexpected symlink in the clip store: {name!r}")
    return path


def nonempty_file(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0


def expiration_plan(conn, root, cutoff):
    best = defaultdict(set)
    protected = set()
    candidates = defaultdict(list)
    for detection_id, name, detected, species, is_bird, locked in conn.execute(RECORDINGS):
        path = clip_path(root, name)
        if locked or not is_bird or detected > cutoff:
            protected.add(path)
        if is_bird:
            winners = best[species.casefold()]
            if len(winners) < KEEP and nonempty_file(path):
                winners.add(path)
                protected.add(path)
        if is_bird and not locked and detected <= cutoff:
            candidates[path].append((detection_id, name))

    # A wrong or unmounted export directory must not clear the database's clip references.
    if not any(best.values()):
        return {}
    return {path: rows for path, rows in candidates.items() if path not in protected}


def retained_renders(conn, expired):
    # Preserve cached spectrograms on versions that can serve them without audio.
    can_retain_render = any(r[1] == "spectrogram_clip_name"
                            for r in conn.execute("PRAGMA table_info(detections)"))
    renders = defaultdict(set)
    if can_retain_render:
        for directory in {p.parent for p in expired}:
            if not directory.is_dir():
                continue
            for png in directory.iterdir():
                if png.suffix not in (".png", ".PNG") or png.is_symlink() or not nonempty_file(png):
                    continue
                renders[directory].add(png.stem)
                if png.suffix == ".png":
                    renders[directory].add(re.sub(r"_[0-9]+px(?:-.+)?$", "", png.stem))
    return renders


def expire_calls(database, clips, now=None, *, dry_run=False):
    cutoff = int(time.time() if now is None else now) - GRACE
    root = clips.resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    uri = database.resolve(strict=True).as_uri() + ("?mode=ro" if dry_run else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True, timeout=15)) as conn, conn:
        if not conn.execute("""SELECT 1 FROM detections WHERE detected_at <= ?
                              AND clip_name IS NOT NULL AND clip_name != '' LIMIT 1""", (cutoff,)).fetchone():
            return 0
        # Rank in a read snapshot so filesystem checks allow WAL capture to continue.
        version = conn.execute("PRAGMA data_version").fetchone()
        conn.execute("BEGIN")
        expired = expiration_plan(conn, root, cutoff)
        if dry_run or not expired:
            return len(expired)
        renders = retained_renders(conn, expired)
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("PRAGMA data_version").fetchone() != version:
            # Another writer committed. Recheck locks, rankings and shared paths
            # under the reservation before removing any recording.
            expired = expiration_plan(conn, root, cutoff)
            renders = retained_renders(conn, expired)
        for path, rows in expired.items():
            # Validate again just before unlinking. Unlink first so a failed unlink
            # leaves its reference intact. A retry reconciles an interrupted commit.
            clip_path(root, str(path.relative_to(root))).unlink(missing_ok=True)
            fields = "clip_name = NULL"
            if path.stem in renders.get(path.parent, ()):
                fields = "spectrogram_clip_name = clip_name, clip_name = NULL"
            conn.executemany(f"UPDATE detections SET {fields} WHERE id = ? AND clip_name = ?", rows)
        return len(expired)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="The station's v2 SQLite file")
    parser.add_argument("--clips", required=True, type=Path, help="The matching audio export directory")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--watch", action="store_true", help="Repeat the sweep every five minutes")
    mode.add_argument("--dry-run", action="store_true", help="Count eligible clip paths without changing files or records")
    args = parser.parse_args()
    while True:
        count = expire_calls(args.database, args.clips, dry_run=args.dry_run)
        if count or not args.watch:
            print(f"{count} clip paths eligible." if args.dry_run else f"Expired {count} clip paths.", flush=True)
        if not args.watch:
            break
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
