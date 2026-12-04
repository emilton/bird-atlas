"""Regenerating gateways must retain an installed paired dashboard."""
import importlib.util
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("gateway_render", Path(__file__).with_name("gateway") / "render.py")
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


class GatewayTests(unittest.TestCase):
    def test_regeneration_upgrades_legacy_templates_before_referencing_new_budgets(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            templates = home / "gateway"
            templates.mkdir()
            for name in ('private.nginx.conf.in','live-locations.conf'):
                source = gateway.HERE / name
                if not source.exists():
                    source = Path(__file__).resolve().parents[1] / 'public-bird-atlas/origin' / name
                shutil.copyfile(source,templates / name)
            current = (gateway.HERE / 'public.nginx.conf.in').read_text()
            legacy = re.sub(r'    # Empty keys exempt reads; presence has its own browsing budget\.\n.*?'
                            r'    limit_req_zone \$atlas_write_key zone=atlas_presence:1m rate=120r/m;\n','',current,flags=re.S)
            legacy = legacy.replace('        "POST:/live/api/microphones/presence" 1;\n','')
            (templates / 'public.nginx.conf.in').write_text(legacy)
            mic = home / '.local/share/bird-atlas-microphones/current'
            mic.mkdir(parents=True)
            for name in ('private.conf','public.conf'):
                (mic / name).touch()
            (mic / 'dashboard-manifest.json').write_text('{"schema":2}')
            with patch.object(Path,'home',return_value=home),patch.object(gateway,'HERE',templates):
                gateway.render(home / 'rendered','owner@example.test','station.example.test')
            rendered = (home / 'rendered/bird-activity-demo/nginx.conf').read_text()
            self.assertIn('map $request_method $atlas_write_key',rendered)
            self.assertIn('zone=atlas_save_posts:1m rate=12r/m;',rendered)
            self.assertIn('zone=atlas_presence:1m rate=120r/m;',rendered)
            self.assertIn('"POST:/live/api/microphones/presence" 1;',rendered)
            for route in ('subscribe','unsubscribe','stars','test','status'):
                self.assertIn(f'"POST:/live/api/push/{route}" 1;',rendered)
            self.assertEqual(gateway.public_request_budgets(rendered),rendered)

    def test_reads_and_browsing_presence_do_not_use_the_settings_post_budget(self):
        root = Path(__file__).resolve().parents[1]
        config = (root / "station-container/gateway/public.nginx.conf.in").read_text()
        mapping = re.search(r'map \$request_method \$atlas_write_key \{(.*?)\}',config,re.S)[1]
        self.assertIn('default "";',mapping)
        self.assertIn('POST $server_port;',mapping)
        self.assertNotRegex(mapping,r'\b(?:GET|HEAD)\b')
        self.assertIn('limit_req_zone $atlas_write_key zone=atlas_save_posts:1m rate=12r/m;',config)
        self.assertIn('limit_req_zone $atlas_write_key zone=atlas_presence:1m rate=120r/m;',config)
        controls = (root / "public-bird-atlas/origin/microphone-controls.conf.in").read_text()
        presence = re.search(r'location = /live/api/microphones/presence \{(.*?)^\}',controls,re.M|re.S)[1]
        self.assertIn('limit_req zone=atlas_presence burst=30 nodelay;',presence)
        self.assertNotIn('atlas_save_posts',presence)
        self.assertIn('client_max_body_size 256;',presence)
        self.assertIn('proxy_set_header Origin $http_origin;',presence)
        self.assertIn('proxy_set_header X-Atlas-Public 1;',presence)
        self.assertIn('proxy_set_header X-Atlas-Owner "";',presence)
        self.assertIn('proxy_pass_request_headers off;',presence)
        controls = controls[:controls.index('location = /live/api/microphones/presence')]
        self.assertIn('(settings|listen|stop)$',controls)
        self.assertIn('limit_req zone=atlas_save_posts burst=10 nodelay;',controls)
        self.assertIn('proxy_set_header X-Bird-Atlas-Password $http_x_bird_atlas_password;',controls)
        self.assertNotIn('limit_req zone=atlas_saves ',controls)
        rules = (root / "public-bird-atlas/origin/live-locations.conf").read_text()
        self.assertNotIn('limit_req zone=atlas_saves ',rules)

    def test_polled_alert_reads_cannot_exhaust_the_settings_save_quota(self):
        source = (Path(__file__).resolve().parents[1] / "public-bird-atlas/origin/live-locations.conf").read_text()
        locations = [(re.compile(pattern), body) for pattern, body in
                     re.findall(r'location ~ "(\^/live/api/push/[^\"]+)" \{(.*?)^\}', source, re.M | re.S)]
        for action in ("config", "status", "subscribe", "unsubscribe", "stars", "test"):
            with self.subTest(action=action):
                matches = [body for pattern, body in locations if pattern.fullmatch("/live/api/push/" + action)]
                self.assertEqual(len(matches), 1, "Every alert route must have exactly one matching handler")
                body = matches[0]
                self.assertEqual("limit_req zone=atlas_save_posts" in body, action not in ("config", "status"))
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
