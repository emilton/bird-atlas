"""Exercise retention with real temporary files and the BirdNET-Go v2 column layout."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import retention
from retention import GRACE, expire_calls


class RetentionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.clips = self.root / "clips"
        self.clips.mkdir()
        self.db = self.root / "station.db"
        self.con = sqlite3.connect(self.db)
        self.addCleanup(self.con.close)
        self.con.executescript("""
            CREATE TABLE detections (id INTEGER PRIMARY KEY,label_id,detected_at,confidence,clip_name);
            CREATE TABLE labels (id INTEGER PRIMARY KEY, scientific_name,label_type_id,taxonomic_class_id);
            CREATE TABLE label_types (id INTEGER PRIMARY KEY,name);
            CREATE TABLE taxonomic_classes (id INTEGER PRIMARY KEY,name);
            CREATE TABLE detection_locks (detection_id);
            INSERT INTO label_types VALUES(1,'species');
            INSERT INTO taxonomic_classes VALUES(1,'Aves'),(2,'Chiroptera');
            INSERT INTO labels VALUES(1,'Cardinalis cardinalis',1,1),(2,'Cyanocitta cristata',1,1),
                                     (3,'Cardinalis cardinalis',1,1),(4,'Bat',1,2);
        """)
        self.now = 2000000000

    def add(self, name, score, age, label=1, locked=False, missing=False):
        if not missing:
            (self.clips / name).write_bytes(b'fixture')
        with self.con:
            key = self.con.execute("INSERT INTO detections(label_id,detected_at,confidence,clip_name) VALUES(?,?,?,?)",
                                   (label, self.now-age, score, name)).lastrowid
            if locked:
                self.con.execute("INSERT INTO detection_locks VALUES(?)", (key,))
        return key

    def sweep(self):
        return expire_calls(self.db, self.clips, self.now)

    def test_ranking_grace_shared_clips_and_displacement(self):
        for i in range(5):
            self.add(f"best{i}.wav", .98901 + i*.0001, GRACE+600, 3 if i%2 else 1)
        self.add("missing.wav", .99999, GRACE+100, missing=True)
        self.add("expire.wav", .98900, GRACE)
        self.add("recent.wav", .80, GRACE-1)
        self.add("shared.wav", .80, GRACE+1)
        self.add("shared.wav", .77, GRACE+2, 2)
        self.add("locked.wav", .70, GRACE, locked=True)
        self.add("bat.wav", .77, GRACE, 4)
        self.add("best1.wav", .9995, GRACE, 1)  # A duplicate reference is one physical recording.
        initial = self.con.execute("SELECT count(*), min(detected_at), max(detected_at) FROM detections").fetchone()
        self.assertEqual(self.sweep(), 2)
        self.assertEqual(initial, self.con.execute("SELECT count(*), min(detected_at), max(detected_at) FROM detections").fetchone())
        self.assertFalse((self.clips / "expire.wav").exists())
        self.assertEqual(self.con.execute("SELECT count(*) FROM detections WHERE clip_name IS NULL").fetchone()[0], 2)
        self.assertEqual(self.sweep(), 0)
        self.add("new-winner.wav", .9996, 0)
        self.now += 1
        self.assertEqual(self.sweep(), 2)
        self.assertEqual({p.name for p in self.clips.iterdir()},
                         {"new-winner.wav","best1.wav","best2.wav","best3.wav","best4.wav",
                          "locked.wav","shared.wav","bat.wav"})

    def test_equal_scores_prefer_newest_then_highest_id(self):
        for i in range(7):
            self.add(f"equal{i}.wav", .9, GRACE + (20 if i==6 else 5))
        self.assertEqual(self.sweep(), 2)
        self.assertEqual({p.name for p in self.clips.iterdir()}, {f"equal{i}.wav" for i in range(1,6)})

    def test_capture_and_lock_can_commit_during_ranking(self):
        self.con.execute("PRAGMA journal_mode=WAL")
        for i in range(5):
            self.add(f"best{i}.wav", .97, GRACE + 1)
        key = self.add("reviewed.wav", .6, GRACE + 1)
        self.add("expired.wav", .5, GRACE + 1)
        plan = retention.expiration_plan
        scans = []

        def concurrent_review(conn, root, cutoff):
            result = plan(conn, root, cutoff)
            scans.append(set(result))
            if len(scans) == 1:
                self.add("new.wav", .8, 0)
                with self.con:
                    self.con.execute("INSERT INTO detection_locks VALUES(?)", (key,))
            return result

        with patch.object(retention, "expiration_plan", concurrent_review):
            self.assertEqual(self.sweep(), 1)
        self.assertEqual(len(scans), 2)
        self.assertTrue((self.clips / "reviewed.wav").is_file())
        self.assertTrue((self.clips / "new.wav").is_file())
        self.assertFalse((self.clips / "expired.wav").exists())

    def test_preview_and_retained_spectrogram(self):
        self.con.execute("ALTER TABLE detections ADD COLUMN spectrogram_clip_name TEXT")
        for i in range(5):
            self.add(f"best{i}.wav", .95, GRACE)
        key = self.add("old.wav", .80, GRACE)
        render = self.clips / "old_400px-raw.png"
        render.write_bytes(b"existing image")
        self.assertEqual(expire_calls(self.db, self.clips, self.now, dry_run=True), 1)
        self.assertTrue((self.clips / "old.wav").exists())
        self.assertEqual(self.sweep(), 1)
        self.assertEqual(self.con.execute("SELECT clip_name,spectrogram_clip_name FROM detections WHERE id=?",
                                         (key,)).fetchone(), (None, "old.wav"))
        self.assertTrue(render.is_file())

    def test_symlink_prevents_deletion_outside_recordings(self):
        self.add("linked.wav", .80, GRACE)
        target=self.root / "unrelated.wav"
        (self.clips/"linked.wav").rename(target)
        (self.clips/"linked.wav").symlink_to(target)
        with self.assertRaises(ValueError):
            self.sweep()
        self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
