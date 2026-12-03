from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
from display import SIZE, phase_frame
from screen_preview import FramePublisher, current_frame
from station import audio_receiving


class PreviewTest(unittest.TestCase):
    def test_publish_sleep_staleness_and_wake(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "screen"
            publisher = FramePublisher(path)
            frame = phase_frame("waiting", current_clock="10:30")
            publisher.present(frame)
            with Image.open(BytesIO(current_frame(path))) as png:
                self.assertEqual((png.size, png.mode, png.tobytes()), (SIZE, "1", frame.tobytes()))
            publisher.present(None)
            self.assertEqual(current_frame(path), b"")
            os.utime(path, (0, 0))
            with self.assertRaises(FileNotFoundError):
                current_frame(path)
            publisher.present(None)
            self.assertEqual(current_frame(path), b"")
            publisher.present(frame)
            self.assertTrue(current_frame(path).startswith(b"\x89PNG"))

    def test_capture_reports_only_recent_audio(self):
        for state, age, expected in [("HEALTHY", 1, True), ("ALARMED", 1, False), ("HEALTHY", 120, False)]:
            stamp = datetime.fromtimestamp(time.time() - age, timezone.utc).isoformat()
            data = {"sources": [{"state": state, "last_dispatch": stamp}]}
            with patch("station.urlopen", return_value=BytesIO(json.dumps(data).encode())):
                self.assertEqual(audio_receiving("http://recorder"), expected)
        with patch("station.urlopen", side_effect=OSError):
            self.assertFalse(audio_receiving("http://recorder"))
