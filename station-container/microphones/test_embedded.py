"""Enforce a single worker, reject enhanced audio and preserve full-mode inputs."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import importlib.util
import json
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parents[1] / "station-lab/pi-kit"))
import inputs
import playback
try:
    import yaml
except ImportError:
    yaml = None
spec = importlib.util.spec_from_file_location("embedded_microphones_server", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class EmbeddedTests(unittest.TestCase):
    def tearDown(self):
        playback.set_enabled(True)

    def test_all_other_workers_stop_before_selected_input_starts_and_full_mode_restores(self):
        usb = "a" * 16
        config = {"primary": {"enabled": True, "name": "Camera"}, usb: {"enabled": True, "name": "USB"}}
        before = deepcopy(config)
        devices = {usb: {"selector": ":1,0"}}
        events = []
        def stop(ident):
            events.append(("stop", ident)); inputs.workers.pop(ident)
        def start(ident, device, profile, **kwargs):
            events.append(("start", ident, kwargs))
            process = Mock(); process.poll.return_value = None
            inputs.workers[ident] = {"process": process, "device": device and device["selector"]}
        process = Mock(); process.poll.return_value = None
        with patch.object(inputs, "workers", {usb: {"process": process, "device": ":1,0"}}), \
                patch.object(inputs, "stop_worker", side_effect=stop), patch.object(inputs, "start_worker", side_effect=start):
            inputs.reconcile(config, devices, {}, {}, {"embedded": True, "microphone": "primary"})
            self.assertEqual(set(inputs.workers), {"primary"})
            self.assertEqual(events, [("stop", usb), ("start", "primary", {"embedded": True})])
            inputs.reconcile(config, devices, {}, {}, {"embedded": False, "microphone": "primary"})
            self.assertEqual(set(inputs.workers), {"primary", usb})
            self.assertEqual(config, before)

    def test_catalog_and_live_preview_are_restricted_to_selected_input(self):
        usb = "a" * 16
        config = {"primary": {"enabled": True, "name": "Camera"}, usb: {"enabled": True, "name": "USB"}}
        mode = {"embedded": True, "microphone": usb}
        with patch.object(server, "load", return_value=config), patch.object(server.station_mode, "read", return_value=mode):
            self.assertEqual([item["id"] for item in server.catalog()], [usb])
            self.assertRaises(server.Conflict, server.ticket, "primary")

    def test_enhanced_endpoint_rejects_request_without_starting_an_encoder(self):
        request = Mock(path="/api/microphones/primary/recordings/42?playback=enhanced", command="GET", headers={}, wfile=BytesIO())
        request.json = lambda status, value, *args: setattr(request, "result", (status, value))
        with patch.object(server, "load", return_value={"primary": {}}), \
                patch.object(server.station_mode, "read", return_value={"embedded": True, "microphone": "primary"}), \
                patch.object(playback.CACHE, "open", side_effect=AssertionError("encoder must not run")):
            server.Handler.do_GET(request)
        self.assertEqual(request.result[0], 409)

    def test_entering_embedded_mode_cancels_an_inflight_encoder(self):
        process = Mock(); process.poll.return_value = None
        with patch.object(playback, "PROCESSES", {process}):
            playback.set_enabled(False)
            process.kill.assert_called_once()
            self.assertRaises(RuntimeError, playback.CACHE.open, Path("unneeded.wav"))

    @unittest.skipUnless(yaml, "requires PyYAML from the recorder runtime")
    def test_one_model_uses_a_separate_config_and_preserves_full_mode_models(self):
        import recorder
        fixture = {"models":{"enabled":["birdnet","perch_v2"]}, "birdnet":{}, "realtime":{}}
        with tempfile.TemporaryDirectory() as temp, patch.object(inputs, "workers", {}):
            path = Path(temp) / "config.yaml"
            def configure(*args):
                path.write_text(yaml.safe_dump(fixture))
            with patch.object(inputs, "PRIMARY_CONFIG", path), patch.object(recorder, "configure", side_effect=configure), \
                    patch.object(recorder, "inputs", return_value=([], [])), patch.object(inputs.subprocess, "Popen") as spawn:
                inputs.start_worker("primary", None, {}, embedded=True)
                self.assertEqual(yaml.safe_load(path.with_name("embedded.yaml").read_text())["models"]["enabled"], ["birdnet"])
                self.assertEqual(yaml.safe_load(path.read_text()), fixture)
                self.assertIn(str(path.with_name("embedded.yaml")), spawn.call_args.args[0])
                inputs.start_worker("primary", None, {})
                self.assertIn(str(path), spawn.call_args.args[0])
                self.assertEqual(yaml.safe_load(path.read_text()), fixture)


if __name__ == "__main__":
    unittest.main()
