import base64
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

import detector_settings as settings
import live
import station_status


JAY = "Cyanocitta cristata"
ROBIN = "Turdus migratorius"


class DetectorProfileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": temp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_legacy_profile_and_history(self):
        self.assertEqual(settings.read(), {"window_s": 3, "overlap_s": .75, "threshold": .60, "species_thresholds": {}})
        dest = settings.location()
        dest.parent.mkdir(parents=True)
        dest.write_text('{"window_s":3,"overlap_s":1.5}')
        self.assertEqual(settings.read()["threshold"], .70)
        changed = settings.write({**settings.profile(), "species_thresholds": {JAY.lower(): .85, ROBIN: .40}})
        self.assertEqual(changed["species_thresholds"], {JAY: .85, ROBIN: .40})
        first = settings.state()[1][0]["changes"]
        self.assertEqual(first, {"overlap_s":[1.5,.75],"threshold":[.70,.60],"species_thresholds":{JAY:[None,.85],ROBIN:[None,.40]}})
        self.assertEqual(settings.write(changed), changed)
        self.assertEqual(len(settings.state()[1]), 1)
        edited = settings.write({"window_s":3,"overlap_s":0})
        self.assertEqual(edited, {**changed, "overlap_s":0})
        cleared = settings.write({**edited,"threshold":0,"species_thresholds":{ROBIN:1}})
        self.assertNotIn(JAY, cleared["species_thresholds"])
        self.assertEqual(settings.state()[1][-1]["changes"]["species_thresholds"][JAY], [.85,None])

    def test_invalid_save_is_atomic(self):
        base = settings.write(settings.profile())
        for change in ({"window_s":2}, {"overlap_s":3}, {"threshold":float("nan")}, {"threshold":True},
                       {"threshold":1.1}, {"species_thresholds":{JAY:-.3}}, {"species_thresholds":[]},
                       {"species_thresholds":{"Imaginary bird":.8}}, {"species_thresholds":{JAY:.8,JAY.lower():.1}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                settings.write({**base, **change})
        self.assertEqual(settings.state(), (base, []))

    def test_native_threshold_mapping(self):
        with patch.object(live, "ort_path", return_value=Path("/test/runtime")):
            cfg = live.config(Path("/test"), 123, 456, 3, .75, .6, {JAY:.85, ROBIN:.4})
        self.assertEqual((cfg["birdnet"]["threshold"], cfg["birdnet"]["overlap"]), (.6,.75))
        self.assertEqual(cfg["realtime"]["species"]["config"], {JAY.lower():{"threshold":.85}, ROBIN.lower():{"threshold":.4}})

    def test_status_uses_the_running_session(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            proc, groups, results = root/"proc", root/"cgroups", root/"run"
            pid = proc/"234"
            pid.mkdir(parents=True)
            results.mkdir()
            (groups/"bench").mkdir(parents=True)
            (pid/"comm").write_text("python3")
            (pid/"cmdline").write_bytes(b"python3\0hour_benchmark.py\0--out\0"+os.fsencode(results)+b"\0")
            (pid/"status").write_text("State: S (sleeping)\n")
            (pid/"cgroup").write_text("0::/bench\n")
            (groups/"bench/cgroup.events").write_text("populated 1\nfrozen 1\n")
            (results/"run.json").write_text('{"threshold":0.7,"thermal_target_c":60}')
            (results/"telemetry.csv").write_text("elapsed_s,phase,cpu\n20,replay-1.5,17\n21,liv")
            with patch.object(station_status, "PROC", proc), patch.object(station_status, "CGROUP", groups):
                detector, runs = station_status.workloads()
            self.assertEqual(detector, "Idle")
            self.assertEqual((runs[0]["state"],runs[0]["phase"],runs[0]["overlap_s"],runs[0]["threshold"]),
                             ("Paused","replay",1.5,.7))
            self.assertEqual(station_status.cpu_percent((100,60),(120,75)),25)

    def test_browser_preconnection_does_not_block_requests(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), settings.Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with socket.create_connection(server.server_address), urlopen(
                        f"http://127.0.0.1:{server.server_port}/api/detector",timeout=2) as response:
                    self.assertEqual(json.load(response)["threshold"], .6)
            finally:
                server.shutdown()
                thread.join()

    def test_recorder_health_distinguishes_audio_and_persistence(self):
        db = Path(os.environ["XDG_CONFIG_HOME"]) / "db"
        env = {"BIRD_ATLAS_AUDIO_HEALTH_URL": "http://recorder/audio", "BIRD_ATLAS_DATABASE": str(db)}
        with patch.dict(os.environ, env), patch.object(station_status, "urlopen", side_effect=OSError):
            health = station_status.recorder_services("Running")
            self.assertEqual(health["Audio watchdog"], "Unavailable")
            self.assertEqual(health["Last stored detection"], "Database unavailable")
            self.assertFalse(db.exists())
        conn = sqlite3.connect(db)
        with conn:
            conn.execute("CREATE TABLE detections(detected_at INTEGER)")
            conn.execute("INSERT INTO detections VALUES(1600000000)")
        conn.close()
        audio = BytesIO(b'{"sources":[{"state":"HEALTHY"},{"state":"ALARMED"}]}')
        with patch.dict(os.environ, env), patch.object(station_status, "urlopen", return_value=audio):
            health = station_status.recorder_services("Running")
            self.assertEqual(health["Audio watchdog"], "1 of 2 sources healthy")
            self.assertIn("2020-", health["Last stored detection"])

    @unittest.skipUnless(hasattr(settings.hashlib, "scrypt"), "requires Python with OpenSSL scrypt")
    def test_public_profile_setup_and_password_save(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), settings.Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            origin = f"http://127.0.0.1:{server.server_port}"
            url = origin + "/api/public/detector"
            headers = {"Origin": origin, "Content-Type": "application/json", "If-Match": settings.revision(settings.read())}
            body = json.dumps({**settings.profile(), "threshold": .82}).encode()
            try:
                with self.assertRaises(HTTPError) as missing:
                    urlopen(Request(url, data=body, headers=headers))
                self.assertEqual(missing.exception.code, 503)
                with patch.object(settings, "getpass", return_value="fixture"):
                    settings.set_password()
                with self.assertRaises(HTTPError) as denied:
                    urlopen(Request(url, data=body, headers=headers))
                self.assertEqual(denied.exception.code, 401)
                headers["X-Bird-Atlas-Password"] = base64.b64encode(b"fixture").decode()
                with urlopen(Request(url, data=body, headers=headers)) as saved:
                    self.assertEqual(json.load(saved)["threshold"], .82)
                with self.assertRaises(HTTPError) as conflict:
                    urlopen(Request(url, data=body, headers=headers))
                self.assertEqual(conflict.exception.code, 412)
            finally:
                server.shutdown()
                thread.join()

    def test_connected_api(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), settings.Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            origin = f"http://127.0.0.1:{server.server_port}"
            url = origin + "/api/detector"
            try:
                preview = Path(os.environ["XDG_CONFIG_HOME"]) / "frame"
                with patch.dict(os.environ, {"BIRD_ATLAS_SCREEN_FILE": str(preview)}):
                    image_url = origin + "/api/display/current.png"
                    with self.assertRaises(HTTPError) as offline:
                        urlopen(image_url)
                    self.assertEqual(offline.exception.code, 503)
                    preview.write_bytes(b"")
                    with urlopen(image_url) as resp:
                        self.assertEqual(resp.status, 204)
                    preview.write_bytes(b"current pixels")
                    with urlopen(image_url) as resp:
                        self.assertEqual(resp.headers["Content-Type"], "image/png")
                        self.assertEqual(resp.headers["Cache-Control"], "no-store")
                        self.assertEqual(resp.read(), preview.read_bytes())
                public = settings.DASHBOARD
                stat = origin + "/api/status"
                with patch.object(station_status,"snapshot",return_value={"runs":[],"saved":settings.profile()}):
                    with urlopen(Request(stat,headers={"Origin":public})) as response:
                        self.assertEqual(response.headers["Access-Control-Allow-Origin"],public)
                        self.assertEqual(json.load(response)["saved"]["overlap_s"],.75)
                    with self.assertRaises(HTTPError):
                        urlopen(Request(stat,headers={"Origin":"https://example.com"}))
                    with urlopen(Request(stat, method="OPTIONS",headers={"Origin":public,"Access-Control-Request-Method":"GET"})) as response:
                        self.assertEqual(response.status,204)
                    with self.assertRaises(HTTPError):
                        urlopen(Request(url, method="OPTIONS",headers={"Origin":public,"Access-Control-Request-Method":"POST"}))
                with urlopen(url) as resp:
                    current, revision = json.load(resp), resp.headers["ETag"]
                data = {**current, "species_thresholds":{JAY:.85}}
                def submit(origin_header, data, etag):
                    return urlopen(Request(url, data=json.dumps(data).encode(), headers={
                        "Content-Type":"application/json", "Origin":origin_header, "If-Match":etag}))
                with submit(origin,data,revision) as resp:
                    self.assertEqual(json.load(resp), data)
                for source, body, code in (("https://elsewhere.test",data,403), (origin,current,412)):
                    with self.assertRaises(HTTPError) as err:
                        submit(source,body,revision)
                    self.assertEqual(err.exception.code, code)
                with urlopen(url+"/history") as resp:
                    self.assertEqual(json.load(resp)[0]["changes"]["species_thresholds"], {JAY:[None,.85]})
                with urlopen(origin+"/detector-birds.json") as resp:
                    self.assertIn([JAY,"Blue Jay"],json.load(resp))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
