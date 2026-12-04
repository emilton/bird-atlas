"""Exercise persistence, authentication, provider validation and recording alerts."""
from contextlib import closing
from datetime import datetime
from email.message import Message
import base64
import http.client
import io
import importlib.util
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
import http_ece
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException
from requests import Response

spec = importlib.util.spec_from_file_location("atlas_push", Path(__file__).with_name("push.py"))
push = importlib.util.module_from_spec(spec)
spec.loader.exec_module(push)


class PushTests(unittest.TestCase):
    def setUp(self):
        origin = patch.object(push, "ORIGIN", "https://station.example")
        origin.start()
        self.addCleanup(origin.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = patch.object(push, "ROOT", Path(self.temp.name))
        self.root.start()
        self.addCleanup(self.root.stop)
        push.KEY = push.initialize()
        self.now = time.time()
        at = datetime.fromtimestamp(self.now, push.ZONE)
        self.row = [at.hour * 3600 + at.minute * 60 + at.second, "Cardinalis cardinalis", at.date().isoformat(), "a123456789abcdef/42", True, .99]
        self.result = {"rows": [self.row], "species": {self.row[1]: ["Northern Cardinal", "norcar"]}}
        self.receiver = ec.generate_private_key(ec.SECP256R1())
        public = self.receiver.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        enc = lambda data: base64.urlsafe_b64encode(data).decode().rstrip("=")
        self.subscription = {"endpoint": "https://web.push.apple.com/test/abc", "keys": {"auth": enc(b"a" * 16), "p256dh": enc(public)}}
        self.token = "t" * 43
        with closing(push.database()) as con, con:
            con.execute("INSERT INTO settings VALUES('stars',?)", (json.dumps([self.row[1]]),))
            con.execute("INSERT INTO subscriptions VALUES(?,?,?,?)", (push.ident(self.subscription), json.dumps(self.subscription), push.sha256(self.token.encode()).hexdigest(), self.now - 60))

    def test_provider_allowlist_and_real_keys(self):
        self.assertEqual(push.subscription(self.subscription), self.subscription)
        for endpoint in ("http://web.push.apple.com/test", "https://127.0.0.1/test", "https://web.push.apple.com.evil.example/x", "https://fcm.googleapis.com@localhost/x", "https://fcm.googleapis.com:8080/x"):
            with self.assertRaises(ValueError):
                push.subscription({**self.subscription, "endpoint": endpoint})
        with self.assertRaises(ValueError):
            push.subscription({**self.subscription, "keys": {"auth": "aaa", "p256dh": "bbb"}})

    def test_real_web_push_encrypts_the_exact_recording_and_signs_vapid(self):
        response = Response(); response.status_code = 201; response._content = b""
        with patch("requests.Session.post", return_value=response) as post:
            push.send(self.subscription, push.payload(self.row, self.result["species"]))
        encrypted = post.call_args.kwargs
        clear = http_ece.decrypt(encrypted["data"], private_key=self.receiver, auth_secret=b"a" * 16, version="aes128gcm")
        self.assertEqual(json.loads(clear)["url"], push.recording_url(self.row))
        self.assertEqual(encrypted["headers"]["content-encoding"], "aes128gcm")
        self.assertTrue(encrypted["headers"]["Authorization"].startswith("vapid t="))

    def test_unconfigured_public_origin_never_sends_a_notification(self):
        for origin in ("", "https://atlas.example.invalid", "__PUBLIC_ORIGIN__"):
            with self.subTest(origin=origin), patch.object(push, "ORIGIN", origin), patch.object(push, "webpush") as send:
                with self.assertRaisesRegex(ValueError, "public HTTPS origin"):
                    push.send(self.subscription, {})
                send.assert_not_called()

    def test_early_rejections_consume_bounded_post_bodies_before_closing(self):
        raw = json.dumps({"subscription": self.subscription, "token": self.token}).encode()
        for origin, expected in (("https://atlas.example.invalid", 503), ("https://station.example", 403)):
            with self.subTest(status=expected), patch.object(push, "ORIGIN", origin):
                request = push.Handler.__new__(push.Handler)
                request.path = "/api/push/subscribe"
                request.headers = Message()
                request.headers["Origin"] = "https://other.example"
                request.headers["Content-Type"] = "application/json"
                request.headers["Content-Length"] = str(len(raw))
                request.rfile = io.BytesIO(raw)
                response = []
                def reply(status, data):
                    self.assertEqual(request.rfile.tell(), len(raw), "Do not close while the client is still posting")
                    response.append(status)
                request.reply = reply
                request.do_POST()
                self.assertEqual(response, [expected])

    def test_an_oversized_post_is_rejected_without_draining_or_changing_enrollment(self):
        request = push.Handler.__new__(push.Handler)
        request.path = "/api/push/subscribe"
        request.headers = Message()
        request.headers["Origin"] = push.ORIGIN
        request.headers["Content-Type"] = "application/json"
        request.headers["Content-Length"] = "65537"
        with patch.object(push, "manage") as manage:
            from unittest.mock import Mock
            request.rfile = Mock()
            request.reply = Mock()
            request.do_POST()
            request.rfile.read.assert_not_called()
            manage.assert_not_called()
            self.assertEqual(request.reply.call_args.args[0], 400)

    def test_starring_does_not_replay_earlier_recordings(self):
        with closing(push.database()) as con, con:
            push.save_stars(con, [])
            push.save_stars(con, [self.row[1]])
        with patch.object(push, "send") as send:
            push.process(self.result, self.now + 1)
            send.assert_not_called()

    def test_starred_saved_recording_persists_and_groups_calls(self):
        with patch.object(push, "send") as send:
            push.process(self.result, self.now)
            self.assertEqual(send.call_count, 1)
            message = send.call_args.args[1]
            query = parse_qs(urlsplit(message["url"]).query)
            self.assertEqual(query, {"mic": ["a123456789abcdef"], "date": [self.row[2]], "clip": ["42"]})
            push.KEY = push.initialize()  # Restart keeps delivery receipts and VAPID identity.
            push.process(self.result, self.now + 15)
            another = [*self.row[:3], "primary/43", *self.row[4:]]
            push.process({**self.result, "rows": [another]}, self.now + 20)
            self.assertEqual(send.call_count, 1)
        with closing(push.database()) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM deliveries WHERE sent IS NOT NULL").fetchone()[0], 1)

    def test_unstarred_missing_old_and_before_subscription_do_not_send(self):
        rows = [[*self.row[:4], False, .99], [self.row[0], "Other bird", *self.row[2:]]]
        with patch.object(push, "send") as send:
            push.process({**self.result, "rows": rows}, self.now)
            push.process(self.result, self.now + 301)
            with closing(push.database()) as con, con:
                con.execute("UPDATE subscriptions SET since=?", (self.now + 5,))
            push.process(self.result, self.now)
            send.assert_not_called()

    def test_transient_failure_retries_and_expired_subscriptions_are_removed(self):
        response = Response(); response.status_code = 503
        with patch.object(push, "send", side_effect=WebPushException("temporary", response=response)) as send:
            push.process(self.result, self.now)
            push.process(self.result, self.now + 15)
            self.assertEqual(send.call_count, 1)
        with patch.object(push, "send") as send:
            push.process(self.result, self.now + 61)
            self.assertEqual(send.call_count, 1)
        with closing(push.database()) as con, con:
            con.execute("DELETE FROM deliveries")
        response.status_code = 410
        with patch.object(push, "send", side_effect=WebPushException("gone", response=response)):
            push.process(self.result, self.now)
        with closing(push.database()) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM subscriptions").fetchone()[0], 0)

    def test_authenticated_stars_and_device_lifecycle_over_http(self):
        path = str(Path(self.temp.name) / "test.sock")
        with push.Server(path, push.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            def request(action, body, origin=push.ORIGIN):
                connection = http.client.HTTPConnection("localhost")
                connection.sock = socket.socket(socket.AF_UNIX); connection.sock.connect(path)
                connection.request("POST", "/api/push/" + action, json.dumps(body), {"Content-Type": "application/json", "Origin": origin})
                result = connection.getresponse(); code, data = result.status, json.load(result)
                connection.close(); return code, data
            try:
                with patch.object(push, "authorized", return_value=401):
                    with patch.object(push, "ORIGIN", "https://atlas.example.invalid"):
                        for action in ("subscribe", "test"):
                            code, error = request(action, {"subscription": self.subscription, "token": self.token})
                            self.assertEqual(code, 503)
                            self.assertIn("public HTTPS origin", error["error"])
                    self.assertEqual(request("stars", {"stars": []})[0], 401)
                    self.assertEqual(request("stars", {"stars": [], "token": "x" * 43})[0], 401)
                    self.assertEqual(request("stars", {"stars": [], "token": self.token}, "https://evil.example")[0], 403)
                    self.assertEqual(request("stars", {"stars": [], "token": self.token})[0], 200)
                    request("stars", {"stars": [self.row[1]], "species": self.row[1], "starred": True, "token": self.token})
                    request("stars", {"stars": ["Other bird"], "species": "Other bird", "starred": True, "token": self.token})
                    self.assertEqual(set(push.config()["stars"]), {self.row[1], "Other bird"})
                    code, saved = request("subscribe", {"subscription": self.subscription, "token": self.token})
                    self.assertEqual(code, 200)
                    self.assertEqual(request("status", {"token": self.token})[1]["subscribed"], False)
                    self.assertEqual(request("status", {"token": saved["token"]})[1]["subscribed"], True)
                    self.assertTrue(request("status", {"token": saved["token"], "subscription": self.subscription})[1]["subscribed"])
                    other = {**self.subscription, "endpoint": self.subscription["endpoint"] + "/other"}
                    self.assertFalse(request("status", {"token": saved["token"], "subscription": other})[1]["subscribed"])
                    self.assertEqual(request("unsubscribe", {"token": saved["token"]})[0], 200)
                    self.assertEqual(request("status", {"token": saved["token"]})[1]["subscribed"], False)
            finally:
                server.shutdown(); thread.join()


if __name__ == "__main__":
    unittest.main()
