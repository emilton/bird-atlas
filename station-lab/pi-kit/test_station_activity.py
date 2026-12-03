"""Exercise the packaged site's read paths with an isolated BirdNET-Go v2 recorder."""
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from station_activity import media, read_activity, revision


class ActivityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.db = self.root / "observations.db"
        self.zone = ZoneInfo("America/Chicago")
        self.now = datetime(2026, 11, 1, 8, tzinfo=self.zone)

    def create_recorder(self):
        writer = sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        writer.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE detections (id INTEGER PRIMARY KEY, label_id, detected_at, confidence, clip_name);
            CREATE TABLE labels (id INTEGER PRIMARY KEY, scientific_name, label_type_id, taxonomic_class_id);
            CREATE TABLE label_types (id INTEGER PRIMARY KEY, name);
            CREATE TABLE taxonomic_classes (id INTEGER PRIMARY KEY, name);
            INSERT INTO label_types VALUES(1,'species'),(2,'noise');
            INSERT INTO taxonomic_classes VALUES(1,'Aves'),(2,'Mammalia');
            INSERT INTO labels VALUES(1,'Turdus migratorius',1,1),(2,'Cyanocitta cristata',1,1),
                (3,'Out of guide',1,1),(4,'Bat',1,2),(5,'Wind',2,NULL);
        """)
        return writer

    def read(self, view, **params):
        return read_activity(view, params, self.db, self.root, self.zone, self.now)

    def test_new_database_and_committed_sightings(self):
        self.assertEqual(self.read("day")["state"], "waiting")
        self.assertFalse(self.db.exists())
        writer = self.create_recorder()
        url = urlsplit("/api/activity/day")
        before = revision(self.db, url, self.now)
        self.assertEqual(self.read("day")["rows"], [])
        # Fall-back day contains both occurrences of 01:30 and one local midnight.
        stamps = [datetime.fromisoformat(value).timestamp() for value in (
            "2026-10-31T23:59:59-05:00","2026-11-01T01:30:00-05:00",
            "2026-11-01T01:30:00-06:00","2026-11-02T00:00:00-06:00")]
        (self.root / "clip.wav").write_bytes(b"retained")
        writer.executemany("INSERT INTO detections VALUES(?,?,?,?,?)", [
            (1,2,stamps[0],.81,None),(2,1,stamps[1],.93,"clip.wav"),(3,3,stamps[2],.77,"gone.wav"),
            (4,2,stamps[3],.84,None),(5,4,stamps[1],.99,None),(6,5,stamps[2],.98,None)])
        self.assertEqual(self.read("day")["rows"], [])
        writer.commit()
        self.assertNotEqual(before, revision(self.db, url, self.now))
        day = self.read("day")
        self.assertEqual([row[3] for row in day["rows"]], [3,2])
        self.assertEqual([row[4] for row in day["rows"]], [False,True])
        self.assertEqual(day["species"]["Turdus migratorius"], ["American Robin","amerob"])
        self.assertEqual(day["species"]["Out of guide"], ["Out of guide",None])
        reg = self.read("register", **{"from":"2026-11-01","to":"2026-11-01"})
        self.assertEqual(reg["total"], 4)
        self.assertEqual(sum(item["count"] for _,item in reg["entries"]), 2)
        self.assertEqual(self.read("calls", species="Turdus migratorius")["calls"][0]["id"], 2)
        self.assertEqual(self.read("calls", species="Out of guide")["calls"], [])
        self.assertEqual(self.read("register")["first"], "2026-10-31")

    def test_missing_invalid_and_external_clips(self):
        self.assertRaises(ValueError, self.read, "register", **{"from":"2026-03-25","to":"2026-03-24"})
        self.db.touch()
        self.assertRaises(sqlite3.OperationalError, self.read, "register")
        (self.root / "linked.wav").symlink_to(self.db)
        for name in ("../clip.wav", "linked.wav", "/outside.mp3", "observations.db", "missing.wav"):
            self.assertIsNone(media(self.root,name))

    def test_register_confidence_uses_all_sightings_in_range(self):
        writer = self.create_recorder()
        now = self.now.timestamp()
        writer.executemany("INSERT INTO detections VALUES(?,?,?,?,?)", [
            (1,1,now-2*86400,.99,None),(2,1,now,.91,None),(3,1,now,.73,"clip.wav"),
            (4,2,now,None,None),(5,3,now,0,None)])
        writer.commit()
        today = dict(self.read("register", **{"from":"2026-11-01","to":"2026-11-01"})["entries"])
        self.assertEqual(today["Turdus migratorius"]["maxConfidence"], .91)
        self.assertIsNone(today["Cyanocitta cristata"]["maxConfidence"])
        self.assertEqual(today["Out of guide"]["maxConfidence"], 0)
        self.assertEqual(dict(self.read("register")["entries"])["Turdus migratorius"]["maxConfidence"], .99)
