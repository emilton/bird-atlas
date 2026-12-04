"""Keep mode changes atomic, validated and separate from detector confidence."""
import json
import os
from pathlib import Path
import tempfile
import unittest
import threading
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from unittest.mock import patch

import detector_settings
import station_mode


class StationModeTests(unittest.TestCase):
    def test_writable_controller_store_preserves_a_read_only_profile(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}):
            original = {"embedded": False, "microphone": "primary"}
            station_mode.write(original)
            profile = station_mode.profile_location()
            before = profile.read_bytes()
            controller = Path(temp) / "controller/station-mode.json"
            profile.parent.chmod(0o500)
            try:
                with patch.dict(os.environ, {"BIRD_ATLAS_STATION_MODE": str(controller)}):
                    self.assertEqual(station_mode.read(), original)
                    wanted = {"embedded": True, "microphone": "a" * 16}
                    station_mode.write(wanted, station_mode.revision(original), ("primary", "a" * 16))
                    self.assertEqual(station_mode.read(), wanted)
                    self.assertEqual(profile.read_bytes(), before)
                    self.assertTrue(controller.is_file())
            finally:
                profile.parent.chmod(0o700)

    def test_native_mode_api_saves_without_changing_detector_profile(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp, "BIRD_ATLAS_EMBEDDED": "1"}):
            with ThreadingHTTPServer(("127.0.0.1", 0), detector_settings.Handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
                try:
                    host = f"http://127.0.0.1:{server.server_port}"
                    with urlopen(host + "/api/detector?station-mode=1") as response:
                        before = json.load(response); etag = response.headers["ETag"]
                    self.assertTrue(before["embedded"])
                    wanted = {"embedded": False, "microphone": "primary"}
                    request = Request(host + "/api/detector", json.dumps({"station_mode": wanted}).encode(),
                                      {"Content-Type":"application/json", "Origin":host, "If-Match":etag})
                    with urlopen(request) as response:
                        self.assertEqual(json.load(response), wanted)
                    self.assertEqual(detector_settings.read(), detector_settings.profile())
                    self.assertFalse(detector_settings.location().exists())
                finally:
                    server.shutdown(); thread.join()

    def test_defaults_save_conflict_and_detector_profile_preservation(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp, "BIRD_ATLAS_EMBEDDED": "1"}):
            self.assertEqual(station_mode.read(), {"embedded": True, "microphone": "primary"})
            detector_settings.write(detector_settings.profile())
            before = detector_settings.location().read_bytes()
            revision = station_mode.revision(station_mode.read())
            wanted = {"embedded": False, "microphone": "a" * 16}
            station_mode.write(wanted, revision, ("primary", "a" * 16))
            self.assertEqual(station_mode.read(), wanted)
            self.assertEqual(detector_settings.location().read_bytes(), before)
            with self.assertRaises(station_mode.ModeChanged):
                station_mode.write({"embedded": True, "microphone": "primary"}, revision)
            self.assertEqual(station_mode.read(), wanted)

    def test_invalid_or_unsaved_microphones_are_rejected(self):
        for value in ({"embedded": "true", "microphone": "primary"}, {"embedded": True, "microphone": "../config"},
                      {"embedded": True}, {"embedded": True, "microphone": "primary", "extra": 1}):
            self.assertRaises(ValueError, station_mode.validate, value)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}):
            self.assertRaises(ValueError, station_mode.write, {"embedded": True, "microphone": "a" * 16})
            self.assertFalse(station_mode.location().exists())


if __name__ == "__main__":
    unittest.main()
