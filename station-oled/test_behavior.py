"""Check OLED timing, preemption and hardware calls without an attached bonnet."""
from concurrent.futures import Future
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np
from PIL import Image

from display import Report, SIZE, boot_animation, phase_frame, screen_phase
from station import CallPlot, Panel, call_tile, capture_running, latest, run
from wifi import WifiStatus


class BehaviorTests(unittest.TestCase):
    def test_listening_follows_the_recorder_pcm(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "card"
            status = root / "Zero_1/pcm0c/sub0/status"
            status.parent.mkdir(parents=True)
            with patch("station.Path", return_value=root):
                self.assertFalse(capture_running(marker))
                marker.write_text("Zero_1\n")
                status.write_text("closed\n")
                self.assertFalse(capture_running(marker))
                status.write_text("state: RUNNING\nowner_pid: 123\n")
                self.assertTrue(capture_running(marker))

    def test_three_complete_matching_launch_passes(self):
        frames = list(boot_animation(Image.new("1", SIZE)))
        signatures = [(im.tobytes(), ms) for im, ms in frames]
        n = len(frames) // 3
        self.assertGreater(len(set(im for im, _ in signatures)), 2)
        self.assertEqual(signatures, signatures[:n] * 3)
        self.assertEqual(sum(ms for _, ms in signatures), 9000)

    def test_idle_boundaries_survive_skipped_ticks(self):
        for now, mode, end in [(0, "listening", 60), (59.99, "listening", 60),
                               (60, "notice", 65), (65, "off", 90), (90, "listening", 95),
                               (95, "off", 120), (300090, "listening", 300095)]:
            with self.subTest(now=now):
                self.assertEqual(screen_phase(now, 0), (mode, end))

    def test_detection_interrupts_every_idle_phase(self):
        for hit in (4, 62, 70, 92):
            with self.subTest(hit=hit):
                self.assertEqual(screen_phase(hit, 0, hit), ("bird", hit + 60))
                self.assertEqual(screen_phase(hit + 59.99, 0, hit), ("bird", hit + 60))
                self.assertEqual(screen_phase(hit + 60, 0, hit), ("listening", hit + 65))
                self.assertEqual(screen_phase(hit + 65, 0, hit), ("off", hit + 90))
                self.assertEqual(screen_phase(hit + 90, 0, hit), ("listening", hit + 95))

    def test_sleep_and_wake_preload_the_rotated_frame(self):
        driver = Mock()
        panel = Panel(driver, 90)
        frame = Image.new("1", SIZE, 255)
        for value in (frame, frame, None, None, frame):
            panel.present(value)
        self.assertEqual([call[0] for call in driver.method_calls],
                         ["image", "show", "poweroff", "image", "show", "write_cmd"])
        self.assertEqual(driver.image.call_args.args[0].size, (128, 32))
        driver.write_cmd.assert_called_once_with(0xAF)

    def test_late_recording_and_superseded_plot(self):
        a = Report(1, "Blue Jay", "blujay", "07:41", "a.wav")
        b = Report(2, "Blue Jay", "blujay", "07:42", "b.wav")
        first, missing, retry = Future(), Future(), Future()
        first.set_running_or_notify_cancel()  # The old calculation can finish after replacement.
        worker = Mock()
        worker.submit.side_effect = [first, missing, retry]
        plot = CallPlot(worker, Path("clips"))
        self.assertIsNone(plot.update(a))
        self.assertIsNone(plot.update(b))
        first.set_result("first bird's tile")
        missing.set_result(None)
        self.assertIsNone(plot.update(b))
        retry.set_result("second bird's tile")
        self.assertEqual(plot.update(b), "second bird's tile")
        self.assertEqual(plot.update(b), "second bird's tile")
        self.assertIsNone(plot.update(None))
        self.assertEqual(worker.submit.call_count, 3)

    def test_real_pcm_uses_the_latest_detections_clip_and_time(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            db = directory / "observations.db"
            with sqlite3.connect(db) as con:
                con.executescript("""
                    CREATE TABLE detections(id, label_id, detected_at, clip_name, begin_time);
                    CREATE TABLE labels(id, scientific_name, label_type_id, taxonomic_class_id);
                    CREATE TABLE label_types(id, name);
                    CREATE TABLE taxonomic_classes(id, name);
                    INSERT INTO label_types VALUES(1,'species');
                    INSERT INTO taxonomic_classes VALUES(1,'Aves');
                    INSERT INTO labels VALUES(1,'Cyanocitta cristata',1,1);
                    INSERT INTO detections VALUES(1,1,100,'old.wav',NULL),(2,1,109,'hit.wav',100000);
                """)
            hit = latest(db, {})
            self.assertEqual((hit.id, hit.clip, hit.call_offset), (2, "hit.wav", 9))
            self.assertIsNone(call_tile(directory, hit.clip, hit.call_offset))
            # Only the reported window contains a 3 kHz call. The middle is silent.
            rate = 16000
            pcm = np.zeros(12 * rate, dtype="<i2")
            pcm[8*rate:10*rate] = 12000 * np.sin(2*np.pi*3000*np.arange(2*rate) / rate)
            with wave.open(str(directory / hit.clip), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(pcm.tobytes())
            self.assertIsNone(call_tile(directory, hit.clip).getbbox())
            tile = np.asarray(call_tile(directory, hit.clip, hit.call_offset))
            self.assertGreater(tile[19:21].sum(), 25)
            padded = np.asarray(call_tile(directory, hit.clip, 4))
            self.assertGreater(padded[19:21].sum(), 10)
            self.assertIsNone(call_tile(directory, "old.wav", hit.call_offset))

    def test_runner_ignores_history_and_restarts_for_a_new_id_of_the_same_species(self):
        now = 0.0
        transitions = []
        render_times = []
        history = Report(1, "Northern Cardinal", "norcar", "06:00")
        new = Report(2, "Blue Jay", "blujay", "07:41")
        repeat = Report(3, "Blue Jay", "blujay", "07:42")

        def latest(*_):
            return repeat if now >= 137 else new if now >= 112 else history

        def advance(duration):
            nonlocal now
            now = round(now + duration, 6)
            if now >= 233:
                raise KeyboardInterrupt

        def render(mode, report, **kwargs):
            render_times.append(now)
            state = (mode, report.id if mode == "bird" else None)
            if not transitions or transitions[-1][1:] != state:
                transitions.append((now, *state))
            return phase_frame(mode, report, **kwargs)

        args = SimpleNamespace(database=Path("observations.db"), clips=None, capture_card_file=None, rotation=90,
                               build=None, model_version="2.4")
        with patch("station.latest", side_effect=latest), patch("station.time.monotonic", side_effect=lambda: now), \
             patch("station.time.sleep", side_effect=advance), patch("station.phase_frame", side_effect=render), \
             patch("station.boot_frame", return_value=Image.new("1", SIZE)), self.assertRaises(KeyboardInterrupt):
            run(Mock(), args, {}, lambda: WifiStatus("hotspot"), lambda: True)
        self.assertEqual(transitions, [
            (9, "listening", None), (69, "notice", None), (74, "off", None),
            (99, "listening", None), (104, "off", None), (112, "bird", 2),
            (137, "bird", 3), (197, "listening", None), (202, "off", None),
            (227, "listening", None), (232, "off", None),
        ])
        self.assertTrue(all(b - a >= 1 for a, b in zip(render_times, render_times[1:])))


if __name__ == "__main__":
    unittest.main()
