"""Shared clip links keep their root URL while reading packaged site assets."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
spec = importlib.util.spec_from_file_location("clip_site_server", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class Request(server.StationHandler):
    def __init__(self, path):
        self.path = path
        self.headers = {}
        self.response_headers = {}
    def local_host(self): return True
    def send_response(self, code): self.status = code
    def send_header(self, name, value): self.response_headers[name] = value
    def end_headers(self): pass
    def send_error(self, code): self.status = code


class ClipAssets(unittest.TestCase):
    def test_root_clip_assets_use_the_same_site_without_redirecting_the_clip_id(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            for name in ("clip.html", "clip.js", "clip.css"):
                (root / name).write_text("asset")
                request = Request("/" + name + "?clip=primary%2F42")
                with patch.object(server, "SITE", root):
                    request.serve_page(head=True)
                self.assertEqual(request.status, 200)
                self.assertNotIn("Location", request.response_headers)
                self.assertEqual(request.path, "/" + name + "?clip=primary%2F42")
                self.assertEqual(request.response_headers["X-Content-Type-Options"], "nosniff")


if __name__ == "__main__":
    unittest.main()
