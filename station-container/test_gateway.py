"""Regenerating gateways must retain an installed paired dashboard."""
import importlib.util
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("gateway_render", Path(__file__).with_name("gateway") / "render.py")
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


class GatewayTests(unittest.TestCase):
    def test_polled_alert_reads_cannot_exhaust_the_settings_save_quota(self):
        source = (Path(__file__).resolve().parents[1] / "public-bird-atlas/origin/live-locations.conf").read_text()
        locations = [(re.compile(pattern), body) for pattern, body in
                     re.findall(r'location ~ "(\^/live/api/push/[^\"]+)" \{(.*?)^\}', source, re.M | re.S)]
        for action in ("config", "status", "subscribe", "unsubscribe", "stars", "test"):
            with self.subTest(action=action):
                matches = [body for pattern, body in locations if pattern.fullmatch("/live/api/push/" + action)]
                self.assertEqual(len(matches), 1, "Every alert route must have exactly one matching handler")
                body = matches[0]
                self.assertEqual("limit_req zone=atlas_saves" in body, action not in ("config", "status"))
                self.assertIn("client_max_body_size 64k;", body)
                self.assertIn("proxy_pass_request_headers off;", body)
                self.assertIn('proxy_set_header X-Atlas-Owner "";', body)
                self.assertIn("proxy_set_header X-Atlas-Public 1;", body)
                self.assertIn("proxy_set_header X-Bird-Atlas-Password $http_x_bird_atlas_password;", body)

    def test_regeneration_preserves_both_paired_includes(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            mic = home / ".local/share/bird-atlas-microphones/current"
            mic.mkdir(parents=True)
            for name in ("private.conf", "public.conf", "dashboard-manifest.json"):
                (mic / name).touch()
            (mic / "dashboard-manifest.json").write_text('{"schema":2}')
            with patch.object(Path, "home", return_value=home):
                gateway.render(home / "rendered", "owner@example.test", "station.example.test")
            private = (home / "rendered/bird-atlas-link/nginx.conf").read_text()
            public = (home / "rendered/bird-activity-demo/live-locations.conf").read_text()
            self.assertEqual(private.count(f"include {mic}/private.conf;"), 1)
            self.assertEqual(public.count(f"include {mic}/public.conf;"), 1)
            self.assertNotIn("proxy_pass", public)

    def test_missing_public_half_stops_before_writing_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            mic = home / ".local/share/bird-atlas-microphones/current"
            mic.mkdir(parents=True)
            (mic / "dashboard-manifest.json").touch()
            with patch.object(Path, "home", return_value=home):
                with self.assertRaisesRegex(ValueError, "public dashboard configuration is missing"):
                    gateway.render(home / "rendered", "owner@example.test", "station.example.test")
            self.assertFalse((home / "rendered").exists())


if __name__ == "__main__":
    unittest.main()
