"""Exercise browser streaming and takeover of an abandoned microphone preview."""
from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "station-lab/pi-kit"))
import server


class LiveAudioTests(unittest.TestCase):
    def test_single_fetch_negotiates_uncompressed_audio_and_keeps_mp3_clients(self):
        samples = bytes.fromhex("7fff800000010000")
        for accept, pcm, mime in [("audio/L16", True, "audio/L16; rate=24000; channels=1"),
                                  ("*/*", False, "audio/mpeg")]:
            @contextmanager
            def fixture(token, raw):
                self.assertEqual((token, raw), ("test", pcm))
                read, write = os.pipe()
                with os.fdopen(write, "wb") as writer:
                    writer.write(samples)
                with os.fdopen(read, "rb") as stream:
                    yield threading.Event(), stream

            handler = Mock(headers={"Accept": accept}, wfile=BytesIO())
            with patch.object(server, "capture", fixture):
                server.Handler.stream(handler, "test")
            handler.send_header.assert_any_call("Content-Type", mime)
            self.assertEqual(handler.wfile.getvalue(), samples)

    def test_explicit_restart_waits_for_old_listener_and_revokes_pending_grants(self):
        stopped = threading.Event()
        with patch.object(server, "tickets", {}), patch.object(server, "held", {}):
            with server.LOCK:
                old = server.ticket(server.PRIMARY)
                server.held[server.PRIMARY] = ("active", stopped)
                with self.assertRaises(server.Conflict):
                    server.ticket(server.PRIMARY)
                self.assertFalse(stopped.is_set())

            def close_listener():
                if stopped.wait(2):
                    with server.listener_released:
                        server.held.pop(server.PRIMARY)
                        server.listener_released.notify_all()

            listener = threading.Thread(target=close_listener)
            listener.start()
            with server.LOCK:
                new = server.ticket(server.PRIMARY, replace=True)
            listener.join()
            self.assertTrue(stopped.is_set())
            self.assertNotIn(old, server.tickets)
            self.assertIn(new, server.tickets)
