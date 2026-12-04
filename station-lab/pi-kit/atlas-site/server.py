"""Serve the installed offline site on the station's existing private settings port."""
import mimetypes
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

# Older installations keep the shared station API in the native recorder kit.
if not Path(__file__).with_name("detector_settings.py").is_file():
    sys.path.append(str(Path.home() / "birdnet-pi-test"))
from detector_settings import Handler, PORT, ThreadingHTTPServer
import station_activity
from portal_presence import default_embedded

SITE = Path(__file__).resolve().with_name("site")
if (SITE / "index.html").is_file():
    os.environ.setdefault("BIRD_ATLAS_EMBEDDED", "1" if default_embedded((SITE / "index.html").read_bytes()) else "0")
LEGACY = {"/": "settings", "/detector.html": "settings", "/settings.html": "settings", "/status.html": "status"}


class StationHandler(Handler):
    def do_POST(self):
        if self.path.startswith("/api/microphones/"):
            return self.send_error(404)
        return super().do_POST()

    def local_host(self):
        allowed = os.getenv("BIRD_ATLAS_HTTP_HOST")
        return super().local_host() or bool(allowed and self.headers.get("Host") == allowed)

    def do_HEAD(self):
        self.serve_page(head=True)

    def do_GET(self):
        self.serve_page(head=False)

    def serve_page(self, head):
        if not self.local_host():
            return self.send_error(403)
        url = urlsplit(self.path)
        if url.path in ("/clip.html", "/clip.js", "/clip.css"):
            url = url._replace(path="/birds" + url.path)
        if url.path.startswith("/api/microphones/"):
            return self.send_error(404)
        if url.path.startswith("/api/activity/"):
            if head and not url.path.startswith("/api/activity/recordings/"):
                return self.send_error(405)
            return station_activity.serve(self, url)
        if url.path in LEGACY or url.path == "/birds":
            bookmark = url.path == "/" and self.headers.get("Host") == "bird-atlas"
            location = "/birds/" if bookmark or url.path == "/birds" else "/birds/atlas/" + LEGACY[url.path] + ".html"
            self.send_response(302)
            self.send_header("Location", location + ("?" + url.query if url.query else ""))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if not url.path.startswith("/birds/"):
            return self.send_error(405) if head else super().do_GET()

        relative = unquote(url.path[len("/birds/"):])
        if relative.endswith("/") or not relative:
            relative += "index.html"
        try:
            path = (SITE / relative).resolve()
            if not path.is_relative_to(SITE) or not path.is_file():
                return self.send_error(404)
            stream = path.open("rb")
        except (ValueError, OSError):
            return self.send_error(404)
        with stream:
            stat = os.fstat(stream.fileno())
            size = stat.st_size
            # Every install has immutable files in a release-specific directory.
            etag = f'"{SITE.parent.name}-{stat.st_mtime_ns:x}-{size:x}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.end_headers()
                return
            start, end = 0, size - 1
            requested = self.headers.get("Range", "")
            partial = bool(requested and not head and self.headers.get("If-Range", etag) == etag)
            if partial:
                span = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", requested)
                if not span or not any(span.groups()):
                    partial = False  # Unsupported ranges receive the whole representation.
                else:
                    left, right = span.groups()
                    start = int(left) if left else max(0, size - int(right))
                    end = min(int(right), size - 1) if left and right else size - 1
                    if end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
            count = end - start + 1
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(count))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", etag)
            immutable = re.search(r"-[0-9a-f]{16}\.(js|css|jpg)$", path.name)
            self.send_header("Cache-Control", "private, max-age=31536000, immutable" if immutable else "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if not head and count:
                try:
                    self.connection.sendfile(stream, offset=start, count=count)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass  # Normal when the browser skips to another call.


if __name__ == "__main__":
    address = (os.getenv("BIRD_ATLAS_LISTEN", "127.0.0.1"), int(os.getenv("BIRD_ATLAS_LISTEN_PORT", PORT)))
    with ThreadingHTTPServer(address, StationHandler) as server:
        server.serve_forever()
