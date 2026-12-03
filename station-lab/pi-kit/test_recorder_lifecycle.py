from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import wave

from recorder_lifecycle import transition


class RecorderLifecycleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "observations.db"
        self.marker = self.db.with_name(".observations.db.recorder-state")

    def add_recording(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("CREATE TABLE clips (name TEXT)")
            con.execute("INSERT INTO clips VALUES ('owl.wav')")

    def test_clean_stop_and_restore(self):
        transition("prepare", self.db, "first")
        self.assertFalse(self.db.exists())
        self.add_recording()
        transition("stopped", self.db, "first")
        self.assertEqual(json.loads(self.marker.read_text())["status"], "clean")
        transition("prepare", self.db, "second")
        transition("stopped", self.db, "first")
        self.assertEqual(json.loads(self.marker.read_text())["status"], "running")
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT * FROM clips").fetchall(), [("owl.wav",)])

    def test_process_dies_with_committed_and_uncommitted_wal_writes(self):
        self.add_recording()
        transition("prepare", self.db, "first")
        writer = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('PRAGMA journal_mode=WAL')
db.execute('PRAGMA wal_autocheckpoint=0')
db.execute("INSERT INTO clips VALUES ('finch.wav')")
db.commit()
db.execute("INSERT INTO clips VALUES ('unfinished.wav')")
os._exit(9)
"""
        status = subprocess.run([sys.executable, "-c", writer, self.db]).returncode
        self.assertEqual(status, 9)
        self.assertTrue(Path(str(self.db) + "-wal").is_file())
        transition("prepare", self.db, "second")
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT name FROM clips ORDER BY rowid").fetchall(),
                             [("owl.wav",), ("finch.wav",)])
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_damaged_and_missing_stores_preserved(self):
        self.add_recording()
        transition("prepare", self.db, "first")
        self.db.write_bytes(b"damaged media")
        with self.assertRaises(sqlite3.DatabaseError):
            transition("prepare", self.db, "second")
        self.assertEqual(self.db.read_bytes(), b"damaged media")
        self.db.unlink()
        with self.assertRaisesRegex(ValueError, "existing database"):
            transition("prepare", self.db, "second")
        self.assertFalse(self.db.exists())

    def test_recovery_reports_truncated_and_missing_wavs_and_keeps_sightings(self):
        clips = self.db.parent / "clips"
        clips.mkdir()
        with wave.open(str(clips / "good.wav"), "wb") as audio:
            audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            audio.writeframes(bytes(20))
        (clips / "short.wav").write_bytes((clips / "good.wav").read_bytes()[:-2])
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("CREATE TABLE detections (id INTEGER PRIMARY KEY, clip_name TEXT)")
            con.executemany("INSERT INTO detections VALUES (?, ?)",
                            [(1, "good.wav"), (2, "short.wav"), (3, "missing.wav")])
        receipt = transition("prepare", self.db, "second")
        self.assertEqual([p["id"] for p in receipt["clip_errors"]], [3, 2])
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT count(clip_name) FROM detections").fetchone(), (3,))

    def test_skipped_unit_has_no_post_stop_side_effects(self):
        helper = Path(__file__).with_name("recorder_lifecycle.py")
        subprocess.run([sys.executable, helper, "stopped", self.db.with_suffix(".yaml")],
                       env=dict(os.environ, SERVICE_RESULT="exec-condition"), check=True)
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
