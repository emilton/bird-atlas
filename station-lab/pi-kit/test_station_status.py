"""Slow hardware/service collection must not consume the HTTP request budget."""
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.error import URLError

import detector_settings
import station_status


PROFILE = {"window_s":3,"overlap_s":.75,"threshold":.6,"species_thresholds":{}}
SAMPLE = {"model":"Test Pi","cpu_percent":13,"detector":"Running","runs":[],
          "services":{"SSH":"Unknown"},"saved":station_status.saved_settings(PROFILE)}


class HealthStatusTests(unittest.TestCase):
    def snapshot(self, url):
        with patch.dict(os.environ, {"BIRD_ATLAS_RECORDER_HEALTH":url}, clear=True), \
                patch.object(station_status, "board_cpu", return_value=0), \
                patch.object(station_status, "hardware_readings", return_value={"model":"Test Pi"}):
            return station_status.snapshot(PROFILE)

    def test_success_after_old_one_second_deadline_is_not_unavailable(self):
        class DelayedHealth(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                threading.Event().wait(1.1)
                body = b'{"status":"healthy"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = HTTPServer(("127.0.0.1", 0), DelayedHealth)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            value = self.snapshot(f"http://127.0.0.1:{server.server_port}/health")
            self.assertEqual(value["detector"], "Running")
            self.assertNotIn("Recorder health", value["services"])
        finally:
            server.shutdown()
            thread.join(2)
            server.server_close()

    def test_timed_out_probe_is_unconfirmed_and_visible(self):
        with patch.object(station_status, "urlopen", side_effect=URLError(TimeoutError())):
            value = self.snapshot("http://127.0.0.1/health")
        self.assertEqual(value["detector"], "Unknown")
        self.assertEqual(value["services"]["Recorder health"], "Timed out")

    def test_connection_failure_remains_unavailable(self):
        with patch.object(station_status, "urlopen", side_effect=ConnectionRefusedError()):
            value = self.snapshot("http://127.0.0.1/health")
        self.assertEqual(value["detector"], "Unavailable")
        self.assertEqual(value["services"]["Recorder health"], "Unavailable")

    def test_audio_watchdog_timeout_is_not_reported_as_a_confirmed_failure(self):
        with patch.dict(os.environ, {"BIRD_ATLAS_AUDIO_HEALTH_URL":"http://127.0.0.1/audio"}, clear=True), \
                patch.object(station_status, "urlopen", side_effect=TimeoutError()):
            value = station_status.recorder_services("Running")
        self.assertEqual(value["Audio watchdog"], "Timed out")


class StatusSamplerTests(unittest.TestCase):
    def settle(self, sampler):
        deadline = time.monotonic() + 1
        while sampler.pending and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertFalse(sampler.pending, "status collection did not finish")

    def test_slow_collection_is_coalesced_and_http_returns_promptly(self):
        release, entered = threading.Event(), threading.Event()
        sampler = station_status.StatusSampler()
        def slow(profile):
            entered.set()
            release.wait(2)
            return SAMPLE
        self.addCleanup(release.set)
        with patch.object(station_status, "snapshot", side_effect=slow) as sample, \
                patch.object(station_status, "hardware_readings", return_value={"model":"Test Pi"}), \
                patch.object(station_status, "_sampler", sampler), \
                patch.object(detector_settings, "read", return_value=PROFILE):
            responses = []
            request = object.__new__(detector_settings.Handler)
            request.path = "/api/status"
            request.headers = {}
            request.local_host = lambda: True
            request.send = lambda status, mime, body: responses.append((status,json.loads(body)))
            began = time.monotonic()
            detector_settings.Handler.do_GET(request)
            self.assertLess(time.monotonic() - began, .25)
            self.assertTrue(entered.wait(1))
            self.assertEqual(responses[0][0], 200)
            self.assertEqual(responses[0][1]["sample_state"], "collecting")
            self.assertEqual(responses[0][1]["detector"], "Unknown")
            # More callers share the same job and see current saved settings.
            updated = {**PROFILE,"threshold":.8}
            for _ in range(5):
                self.assertEqual(sampler.get(updated)["saved"]["threshold"], .8)
            self.assertEqual(sample.call_count, 1)
            release.set()
            self.settle(sampler)

    def test_cache_lifetime_begins_after_collection_and_idle_time_starts_no_jobs(self):
        clock = [100.0]
        release, entered = threading.Event(), threading.Event()
        sampler = station_status.StatusSampler(clock=lambda: clock[0])
        def slow(profile):
            entered.set()
            release.wait(2)
            return SAMPLE
        self.addCleanup(release.set)
        with patch.object(station_status, "snapshot", side_effect=slow) as sample, \
                patch.object(station_status, "hardware_readings", return_value={"model":"Test Pi"}):
            sampler.get(PROFILE)
            self.assertTrue(entered.wait(1))
            clock[0] = 107
            delayed = sampler.get(PROFILE)
            self.assertEqual(delayed["sample_state"], "delayed")
            release.set()
            self.settle(sampler)
            clock[0] = 115
            cached = sampler.get(PROFILE)
            self.assertEqual(cached["sample_state"], "current")
            self.assertEqual(cached["sample_age_s"], 15)
            self.assertEqual(sample.call_count, 1, "a slow first sample must not already be expired")
            self.assertIsNotNone(cached["sampled_at"])
            clock[0] = 1000
            self.assertEqual(sample.call_count, 1, "idle time must not start a periodic worker")
            sampler.get(PROFILE)
            self.settle(sampler)
            self.assertEqual(sample.call_count, 2)

    def test_refresh_errors_are_visible_and_retries_are_bounded(self):
        clock = [100.0]
        sampler = station_status.StatusSampler(clock=lambda: clock[0])
        with patch.object(station_status, "snapshot", side_effect=[SAMPLE,RuntimeError("private filesystem detail"),SAMPLE]) as sample, \
                patch.object(station_status, "hardware_readings", return_value={"model":"Test Pi"}):
            sampler.get(PROFILE)
            self.settle(sampler)
            clock[0] = 111
            sampler.get(PROFILE)
            self.settle(sampler)
            stale = sampler.get(PROFILE)
            self.assertEqual(stale["sample_state"], "stale")
            self.assertEqual(stale["cpu_percent"], 13)
            self.assertIn("RuntimeError", stale["sample_error"])
            self.assertNotIn("private filesystem", stale["sample_error"])
            self.assertEqual(sample.call_count, 2)
            clock[0] = 120
            sampler.get(PROFILE)
            self.assertEqual(sample.call_count, 2)
            clock[0] = 121
            sampler.get(PROFILE)
            self.settle(sampler)
            self.assertEqual(sampler.get(PROFILE)["sample_state"], "current")
            self.assertEqual(sample.call_count, 3)


if __name__ == "__main__":
    unittest.main()
