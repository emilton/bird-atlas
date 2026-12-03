from pathlib import Path
import sys
import os
import tempfile
import unittest
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "station-lab/pi-kit"))
from detector_settings import profile, read, write
from recorder import configure, inputs, sync_native


class RecorderTest(unittest.TestCase):
    def test_source_switch_and_profile_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            url = data / "camera-url"
            url.write_text("rtsp://user:private@camera.lan/live?a=1&b=2\n")
            config = data / "config.yaml"
            configure(config, data, profile(), *inputs("camera", url, ""))
            original = yaml.safe_load(config.read_text())
            self.assertEqual(original["realtime"]["audio"]["sources"], [])
            stream, = original["realtime"]["rtsp"]["streams"]
            self.assertEqual((stream["url"], stream["transport"]), (url.read_text().strip(), "tcp"))
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            original["security"]["sessionsecret"] = "keep me"
            original["realtime"]["species"]["config"] = {"bird": {"threshold": .4, "interval": 20}}
            config.write_text(yaml.safe_dump(original))
            updated = {**profile(), "threshold": .81, "species_thresholds": {"A Species": .9}}
            configure(config, data, updated, *inputs("alsa", url, "USB Audio"))
            saved = yaml.safe_load(config.read_text())
            self.assertEqual(saved["birdnet"]["threshold"], .81)
            self.assertEqual(saved["security"]["sessionsecret"], "keep me")
            self.assertEqual(saved["realtime"]["rtsp"]["streams"], [])
            self.assertEqual(saved["realtime"]["audio"]["sources"][0]["device"], "USB Audio")
            self.assertEqual(saved["realtime"]["species"]["config"],
                             {"bird": {"interval": 20}, "a species": {"threshold": .9}})

    def test_native_sync_seeds_existing_values_and_preserves_audio_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
            root = Path(tmp)
            path = root / "config.yaml"
            camera = [{"name": "Existing camera", "url": "rtsp://camera.lan/audio", "transport": "tcp"}]
            configure(path, root, {**profile(), "overlap_s": 1.5, "threshold": .85}, [], camera)
            before = path.read_bytes()
            sync_native(path)
            self.assertEqual((read()["overlap_s"], read()["threshold"]), (1.5, .85))
            sync_native(path)
            self.assertEqual(path.read_bytes(), before)
            write({**read(), "threshold": .82})
            sync_native(path)
            cfg = yaml.safe_load(path.read_text())
            self.assertEqual(cfg["birdnet"]["threshold"], .82)
            self.assertEqual(cfg["realtime"]["rtsp"]["streams"], camera)

    def test_missing_or_invalid_input_explains_how_to_fix_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "url"
            with self.assertRaisesRegex(ValueError, "camera-url"):
                inputs("camera", file, "")
            file.write_text("file:///private/secret")
            with self.assertRaisesRegex(ValueError, "RTSP") as err:
                inputs("camera", file, "")
            self.assertNotIn("private/secret", str(err.exception))
            file.write_text("https://relay.lan/feed")
            self.assertEqual(inputs("camera", file, "")[1][0]["type"], "http")
