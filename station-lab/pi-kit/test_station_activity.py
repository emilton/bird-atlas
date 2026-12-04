"""Exercise the packaged site's read paths with an isolated BirdNET-Go v2 recorder."""
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from station_activity import BIRDS, media, read_activity, read_clip, revision, serve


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

    def test_archive_keeps_sightings_and_limits_audio_to_72_elapsed_hours(self):
        writer = self.create_recorder()
        cutoff = int(self.now.timestamp()) - 72 * 3600
        (self.root / "clip.wav").write_bytes(b"audio")
        writer.executemany("INSERT INTO detections VALUES(?,1,?,.91,'clip.wav')",
                           [(1, cutoff), (2, cutoff + 1), (3, self.now.timestamp())])
        writer.commit()
        day = self.read("day", date="2026-10-29")
        self.assertEqual((day["date"], day["today"], day["zone"]), ("2026-10-29", "2026-11-01", "CDT"))
        self.assertEqual([(r[3], r[4]) for r in day["rows"]], [(2, True), (1, False)])
        self.assertEqual(self.read("day", date="2026-10-28")["rows"], [])
        self.assertRaises(ValueError, self.read, "day", date="2026-11-02")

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

    def test_all_time_register_reads_the_detection_groups_once_and_keeps_date_bounds(self):
        writer = self.create_recorder()
        writer.executemany("INSERT INTO detections VALUES(?,?,?,.9,NULL)", [
            (1, 1, self.now.timestamp() - 86400), (2, 2, self.now.timestamp()), (3, 1, self.now.timestamp())])
        writer.commit()
        queries = []
        connect = sqlite3.connect
        def traced(*args, **kwargs):
            con = connect(*args, **kwargs)
            con.set_trace_callback(queries.append)
            return con
        with patch("station_activity.sqlite3.connect", side_effect=traced):
            result = self.read("register")
        self.assertEqual((result["total"], result["first"], result["last"]), (3, "2026-10-31", "2026-11-01"))
        self.assertEqual(sum("FROM detections d" in sql for sql in queries), 1)
        queries.clear()
        with patch("station_activity.sqlite3.connect", side_effect=traced):
            ranged = self.read("register", **{"from": "2026-11-01", "to": "2026-11-01"})
        self.assertEqual((ranged["total"], sum(entry["count"] for _, entry in ranged["entries"])), (3, 2))
        self.assertEqual(sum("FROM detections d" in sql for sql in queries), 2)

    def test_exact_clip_metadata_keeps_local_time_and_pruned_sightings(self):
        writer = self.create_recorder()
        epoch = datetime.fromisoformat("2026-11-01T01:30:00-06:00").timestamp()
        (self.root / "clip.wav").write_bytes(b"audio")
        writer.executemany("INSERT INTO detections VALUES(?,?,?,?,?)", [
            (42, 1, epoch, .93, "clip.wav"), (43, 3, epoch, None, "pruned.wav"),
            (44, 4, epoch, .99, "clip.wav"), (45, 5, epoch, .99, "clip.wav")])
        writer.commit()
        result = read_clip(42, self.db, self.root, self.zone)
        self.assertEqual((result["id"], result["source"], result["common_name"], result["guide_code"]),
                         ("42", "station", "American Robin", "amerob"))
        self.assertEqual((result["detected_at"], result["zone"], result["timezone"]),
                         ("2026-11-01T01:30:00-06:00", "CST", "America/Chicago"))
        self.assertEqual(result["audio_url"], "/api/activity/recordings/42")
        self.assertEqual(result["download_url"], "/api/activity/recordings/42?download=1")
        self.assertEqual(result["clip_url"], "/clip.html?clip=42")
        self.assertTrue(result["available"])
        self.assertNotIn(str(self.root), str(result))
        pruned = read_clip(43, self.db, self.root, self.zone)
        self.assertFalse(pruned["available"])
        self.assertIsNone(pruned["audio_url"])
        self.assertIsNone(pruned["download_url"])
        self.assertIsNone(pruned["guide_code"])
        for ident in (44, 45, 999):
            self.assertIsNone(read_clip(ident, self.db, self.root, self.zone))
        (self.root / "clip.wav").unlink()
        self.assertFalse(read_clip(42, self.db, self.root, self.zone)["available"])

    def test_clip_lookup_is_readonly_and_uses_the_detection_primary_key(self):
        self.assertIsNone(read_clip(1, self.db, self.root, self.zone))
        self.assertFalse(self.db.exists())
        writer = self.create_recorder()
        writer.execute("INSERT INTO detections VALUES(42,1,?,.9,NULL)", (self.now.timestamp(),))
        writer.commit()
        queries, connections = [], []
        connect = sqlite3.connect
        def traced(*args, **kwargs):
            connections.append((args, kwargs))
            con = connect(*args, **kwargs)
            con.set_trace_callback(queries.append)
            return con
        with patch("station_activity.sqlite3.connect", side_effect=traced), \
                patch("station_activity.read_activity", side_effect=AssertionError("No day scan")):
            self.assertEqual(read_clip(42, self.db, self.root, self.zone)["id"], "42")
        self.assertIn("?mode=ro", connections[0][0][0])
        self.assertTrue(connections[0][1]["uri"])
        self.assertIn("PRAGMA query_only=ON", queries)
        selects = [sql for sql in queries if sql.startswith("SELECT")]
        self.assertEqual(len(selects), 1)
        self.assertIn("AND d.id=42", selects[0])
        plan = writer.execute("EXPLAIN QUERY PLAN SELECT d.id " + BIRDS + " AND d.id=?", (42,)).fetchall()
        self.assertTrue(any("SEARCH d USING INTEGER PRIMARY KEY" in row[3] for row in plan))

    def test_clip_metadata_offers_original_spectrogram_only_with_audio_in_full_mode(self):
        writer = self.create_recorder()
        writer.execute("INSERT INTO detections VALUES(42,1,?,.9,'clip.wav')", (self.now.timestamp(),))
        writer.commit()
        (self.root / "clip.wav").write_bytes(b"audio")
        with patch("station_activity.recording_transform", side_effect=AssertionError("Metadata must not generate images")):
            for embedded in (True, False):
                with patch("station_mode.read", return_value={"embedded": embedded, "microphone": "primary"}):
                    result = read_clip(42, self.db, self.root, self.zone)
                expected = None if embedded else "/api/activity/recordings/42?spectrogram=1&playback=original"
                self.assertEqual(result["spectrogram_url"], expected)
            (self.root / "clip.wav").unlink()
            with patch("station_mode.read", side_effect=AssertionError("Pruned or unknown clips need no mode read")):
                self.assertIsNone(read_clip(42, self.db, self.root, self.zone)["spectrogram_url"])
                self.assertIsNone(read_clip(999, self.db, self.root, self.zone))

    def test_clip_route_returns_json_and_rejects_unknown_or_parameterized_ids(self):
        from io import BytesIO
        import json
        class Request:
            command = "GET"
            headers = {}
            def __init__(self):
                self.wfile = BytesIO()
                self.response_headers = {}
            def send_response(self, status): self.status = status
            def send_header(self, name, value): self.response_headers[name] = value
            def end_headers(self): pass
            def send_error(self, status): self.status = status
            def send(self, status, kind, body): self.status = status
        writer = self.create_recorder()
        writer.execute("INSERT INTO detections VALUES(42,1,?,.9,NULL)", (self.now.timestamp(),))
        writer.commit()
        with patch("station_activity.paths", return_value=(self.db, self.root)):
            request = Request()
            serve(request, urlsplit("/api/activity/clips/42"))
            self.assertEqual(request.status, 200)
            self.assertEqual(json.loads(request.wfile.getvalue())["id"], "42")
            self.assertEqual(request.response_headers["Content-Type"], "application/json")
            self.assertEqual(request.response_headers["Cache-Control"], "private, no-cache")
            for path, status in (("/api/activity/clips/999", 404), ("/api/activity/clips/-1", 404),
                                 ("/api/activity/clips/42?date=2026-11-01", 400)):
                request = Request(); serve(request, urlsplit(path))
                self.assertEqual(request.status, status)
