"""Read-only release smoke test for a private or public Bird Atlas URL."""
import argparse
from hashlib import sha256
from html.parser import HTMLParser
import json
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen


class StationPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.live = False
        self.assets = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "body":
            self.live = attrs.get("data-source") == "station"
        url = attrs.get("src") if tag == "script" else attrs.get("href") if tag == "link" else None
        if url:
            path = urlsplit(url)
            if path.path in ("activity.css", "activity.js", "station-feed.js"):
                self.assets[path.path] = (url, parse_qs(path.query).get("v", [""])[0])


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify(base, require_recording):
    def get(path, **headers):
        request = Request(urljoin(base, path), headers={"User-Agent": "BirdAtlas-ReleaseCheck/1.0", **headers})
        return urlopen(request, timeout=12)

    def read_json(path):
        with get(path) as response:
            return json.load(response)

    with get(base) as response:
        final = response.geturl()
        check(urlsplit(final).netloc == urlsplit(base).netloc, f"Bookmark changed hosts to {final}")
        home = StationPage()
        home.feed(response.read().decode())
    check(home.live and len(home.assets) == 3, "Missing live station home or versioned assets")
    for url, version in home.assets.values():
        with get(urljoin(final, url)) as response:
            check(sha256(response.read()).hexdigest()[:16] == version, f"Asset version mismatch: {url}")
    for page in ("atlas/index.html", "atlas/settings.html", "atlas/status.html"):
        with get(urljoin(final, page)) as response:
            check(response.headers.get_content_type() == "text/html", f"Expected HTML: {page}")
    day = read_json("/api/activity/day")
    register = read_json("/api/activity/register")
    check(all(data.get("source") == "station" and data.get("state") in ("ready", "waiting")
              for data in (day, register)), "Expected a station activity feed")
    with get("/api/detector") as response:
        check(json.load(response).get("window_s") == 3 and response.headers.get("ETag"), "Missing detector profile or revision")
    check(isinstance(read_json("/api/detector/history"), list), "Missing detector history")
    status = read_json("/api/status")
    check(isinstance(status.get("services"), dict) and "saved" in status, "Missing recorder status")
    with get("/api/display/current.png") as response:
        check(response.status == 204 or response.read(8) == b"\x89PNG\r\n\x1a\n", "Unexpected display image")

    ident = next((row[3] for row in day["rows"] if row[4]), None)
    if ident is None:
        for name, entry in register["entries"]:
            if entry.get("recorded"):
                calls = read_json("/api/activity/calls?" + urlencode({"species": name}))["calls"]
                if calls:
                    ident = calls[0]["id"]
                    break
    if ident is not None:
        with get(f"/api/activity/recordings/{ident}", Range="bytes=0-11") as response:
            check(response.status == 206 and response.headers.get("Content-Range", "").startswith("bytes 0-11/")
                  and len(response.read(13)) == 12, "Recording range request failed")
    elif require_recording:
        raise RuntimeError("Expected a playable recording in this station's history")
    print(f"{final} · {register['total']} sightings · recorder {status.get('detector')} · "
          + ("recording range verified" if ident is not None else "empty recording library"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Station home, including /birds/ for a direct backend URL")
    parser.add_argument("--require-recording", action="store_true")
    args = parser.parse_args()
    verify(args.url, args.require_recording)
