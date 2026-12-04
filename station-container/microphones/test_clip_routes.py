"""Exact clip reads must preserve each microphone's local ID namespace."""
from datetime import datetime
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "station-lab/pi-kit"))
import server


class Request(server.Handler):
    def __init__(self, path):
        self.path = path
        self.command = "GET"
        self.headers = {}
    def json(self, code, data, etag=None):
        self.result = code, data
    def send_error(self, code):
        self.result = code, None


class ClipRoutes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sources = {"primary": {"name": "Front garden"}, "a123456789abcdef": {"name": "Back garden"}}
        for source, score in zip(self.sources, (.91, .82)):
            root = self.root / source
            (root / "clips").mkdir(parents=True)
            (root / "clips/call.wav").write_bytes(b"audio")
            with sqlite3.connect(root / "observations.db") as con:
                con.executescript("""
                    CREATE TABLE detections(id INTEGER PRIMARY KEY,label_id,detected_at,confidence,clip_name);
                    CREATE TABLE labels(id INTEGER PRIMARY KEY,scientific_name,label_type_id,taxonomic_class_id);
                    CREATE TABLE label_types(id INTEGER PRIMARY KEY,name);
                    CREATE TABLE taxonomic_classes(id INTEGER PRIMARY KEY,name);
                    INSERT INTO labels VALUES(1,'Turdus migratorius',1,1);
                    INSERT INTO label_types VALUES(1,'species');
                    INSERT INTO taxonomic_classes VALUES(1,'Aves');
                """)
                epoch = datetime(2026, 12, 3, 14, 30, tzinfo=ZoneInfo("America/Chicago")).timestamp()
                con.execute("INSERT INTO detections VALUES(42,1,?,?,?)", (epoch, score, "call.wav"))

    def read(self, path, head=False):
        request = Request(path)
        with patch.object(server, "load", return_value=self.sources), \
                patch.object(server, "root_for", side_effect=lambda source: self.root / source), \
                patch.object(server, "query", side_effect=AssertionError("No day scan")), \
                patch.object(server.matches, "refresh", side_effect=AssertionError("No index mutation")):
            request.do_HEAD() if head else request.do_GET()
        return request.result

    def test_same_id_selects_exact_source_and_preserves_display_name(self):
        for source, score in zip(self.sources, (.91, .82)):
            code, clip = self.read("/api/microphones/" + source + "/clips/42")
            self.assertEqual(code, 200)
            self.assertEqual((clip["id"], clip["source"], clip["confidence"]), ("42", source, score))
            self.assertEqual(clip["microphone_name"], self.sources[source]["name"])
            self.assertEqual(clip["audio_url"], "/api/microphones/" + source + "/recordings/42")
            self.assertEqual(clip["clip_url"], "/clip.html?clip=" + source + "%2F42")
            self.assertNotIn(str(self.root), str(clip))

    def test_pruned_and_missing_recordings_remain_distinct(self):
        (self.root / "primary/clips/call.wav").unlink()
        code, clip = self.read("/api/microphones/primary/clips/42")
        self.assertEqual(code, 200)
        self.assertFalse(clip["available"])
        self.assertIsNone(clip["audio_url"])
        for path in ("/api/microphones/primary/clips/999", "/api/microphones/all/clips/42",
                     "/api/microphones/b123456789abcdef/clips/42", "/api/microphones/primary/clips/-1",
                     "/api/microphones/primary/clips/1234567890123456789"):
            self.assertEqual(self.read(path)[0], 404)
        self.assertEqual(self.read("/api/microphones/primary/clips/42?source=other")[0], 400)
        self.assertEqual(self.read("/api/microphones/primary/clips/42", head=True)[0], 405)

    def test_gateway_exposes_only_the_named_page_assets_and_exact_clip_read_routes(self):
        rules = (HERE.parents[1] / "public-bird-atlas/origin/live-locations.conf").read_text()
        patterns = re.findall(r'location ~ "([^"]+)" \{', rules)
        for path in ("/live/clip.html", "/live/clip.js", "/live/clip.css", "/live/api/activity/clips/42",
                     "/live/api/microphones/primary/clips/42", "/live/api/microphones/a123456789abcdef/clips/42"):
            self.assertTrue(any(re.fullmatch(pattern, path) for pattern in patterns), path)
        for path in ("/live/clip.py", "/live/api/microphones/all/clips/42", "/live/api/activity/clips/-1",
                     "/live/api/microphones/primary/clips/42/secret", "/live/api/activity/clips/1234567890123456789"):
            self.assertFalse(any(re.fullmatch(pattern, path) for pattern in patterns), path)
        aliases = (HERE / "private.conf.in").read_text()
        for name in ("clip.html", "clip.js", "clip.css"):
            self.assertIn("location = /" + name + " { rewrite ^ /birds/" + name + " last; }", aliases)

    def test_spectrogram_metadata_keeps_exact_microphone_route_and_respects_embedded_mode(self):
        for embedded in (True, False):
            with patch.object(server.station_mode, "read", return_value={"embedded": embedded, "microphone": "primary"}), \
                    patch.object(server, "recording_transform", side_effect=AssertionError("No encoder during metadata")):
                for source in self.sources:
                    code, clip = self.read("/api/microphones/" + source + "/clips/42")
                    self.assertEqual(code, 200)
                    expected = None if embedded else "/api/microphones/" + source + "/recordings/42?spectrogram=1&playback=original"
                    self.assertEqual(clip["spectrogram_url"], expected)


if __name__ == "__main__":
    unittest.main()
