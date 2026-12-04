"""Validate and verify the public/private dashboard as one release."""
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MANIFEST = "dashboard-manifest.json"
EDITIONS = {"public": "public-site", "private": "site"}
REVISION = re.compile(rb'<meta name="bird-atlas-dashboard" content="([0-9a-f]{64})">')
REQUIRED = {"index.html", "activity.js", "activity.css", "station-feed.js",
            "atlas/settings.html", "atlas/status.html"}


def digest(data):
    return sha256(data).hexdigest()


def remove_legacy_thumbnails(pages):
    """Remove obsolete aliases only after checking the installed site's consumers."""
    possible = {name for name in pages if re.fullmatch(r"atlas/species/images/[a-z0-9]+\.jpg", name)}
    if not possible:
        return []
    catalog = pages.get("atlas/articles.json")
    if not catalog:
        return []
    species = json.loads(catalog)["species"]
    aliases = {"atlas/species/images/" + code + ".jpg" for code in species} & possible
    if not aliases:
        return []
    codes = {Path(name).stem for name in aliases}
    for name, data in pages.items():
        if not name.endswith((".html", ".js", ".json", ".css", ".txt")):
            continue
        for match in re.finditer(rb'(?:species/)?images/([a-z0-9]+)\.jpg', data):
            if match[1].decode() in codes:
                raise ValueError("Legacy thumbnail is still referenced by " + name + ": " + match[1].decode())
        if (re.search(rb'''(?:species/)?images/["']\s*\+\s*(?:encodeURIComponent\(\s*bird\.guide\s*\)|bird\.guide)\s*\+\s*["']\.jpg''', data)
                or re.search(rb'(?:species/)?images/\$\{\s*bird\.guide\s*\}\.jpg', data)):
            raise ValueError("Legacy thumbnail URLs are still constructed by " + name)
    for name in aliases:
        del pages[name]
    return sorted(aliases)


def release_manifest(files):
    """Stamp both editions from the complete paired build, including controls/media."""
    for pages in files.values():
        remove_legacy_thumbnails(pages)
    before = {edition: {name: digest(data) for name, data in sorted(pages.items())}
              for edition, pages in files.items()}
    revision = digest(json.dumps(before, sort_keys=True, separators=(",", ":")).encode())
    tag = f'<meta name="bird-atlas-dashboard" content="{revision}">'.encode()
    for pages in files.values():
        for name, data in pages.items():
            if name.endswith(".html"):
                if data.count(b"</head>") != 1 or REVISION.search(data):
                    raise ValueError("Unexpected dashboard template: " + name)
                pages[name] = data.replace(b"</head>", tag + b"</head>")
    return {"schema": 2, "revision": revision,
            "editions": {edition: {name: digest(data) for name, data in sorted(pages.items())}
                         for edition, pages in files.items()}}


def validate_release(root):
    root = Path(root)
    manifest = json.loads((root / MANIFEST).read_text())
    if manifest.get("schema") not in (1, 2) or set(manifest["editions"]) != set(EDITIONS):
        raise ValueError("A complete public/private dashboard pair is required.")
    if manifest["schema"] == 2 and manifest["editions"]["public"] != manifest["editions"]["private"]:
        raise ValueError("Both addresses must serve the same website files.")
    before, contents = {}, {}
    for edition, directory in EDITIONS.items():
        if manifest["schema"] == 2:
            directory = "site"
        expected = manifest["editions"][edition]
        if not REQUIRED.issubset(expected):
            raise ValueError("Incomplete " + edition + " dashboard")
        contents[edition], before[edition] = {}, {}
        for name, expected_hash in expected.items():
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or not re.fullmatch(r"[A-Za-z0-9./-]+", name):
                raise ValueError("Invalid dashboard path: " + name)
            data = (root / directory / name).read_bytes()
            if digest(data) != expected_hash:
                raise ValueError("Dashboard checksum mismatch: " + edition + "/" + name)
            if name.endswith(".html"):
                tags = REVISION.findall(data)
                if tags != [manifest["revision"].encode()]:
                    raise ValueError("Mismatched dashboard revision: " + edition + "/" + name)
            before[edition][name] = digest(REVISION.sub(b"", data))
            contents[edition][name] = data
        home = contents[edition]["index.html"]
        for name in ("activity.js", "activity.css", "station-feed.js"):
            if f'{name}?v={expected[name][:16]}'.encode() not in home:
                raise ValueError("Unversioned dashboard asset: " + edition + "/" + name)
        # Older verified releases remain valid rollback candidates. A release
        # containing the new standalone player must own every player dependency.
        if "clip.html" in expected:
            clip = contents[edition]["clip.html"]
            for name in ("activity.css", "clip.css", "clip.js"):
                if name not in expected or f'{name}?v={expected[name][:16]}'.encode() not in clip:
                    raise ValueError("Missing or unversioned clip asset: " + edition + "/" + name)
    revision = digest(json.dumps(before, sort_keys=True, separators=(",", ":")).encode())
    if revision != manifest["revision"]:
        raise ValueError("Dashboard pair was built from different revisions.")
    for name in ("activity.js", "activity.css", "atlas/status.html"):
        if contents["public"][name] != contents["private"][name]:
            raise ValueError("Shared dashboard files differ: " + name)
    if not contents["private"]["station-feed.js"].endswith(contents["public"]["station-feed.js"]):
        raise ValueError("Private station feed does not contain the shared public feed.")
    return manifest


def read(url, **headers):
    for attempt in range(5):
        try:
            with urlopen(Request(url, headers={"Cache-Control": "no-cache", **headers}), timeout=8) as response:
                return response.status, response.read()
        except HTTPError as error:
            if error.code != 429 or attempt == 4:
                raise
            # Verification shares the online gateway's rate limit with visitors.
            # Let its request budget recover instead of restarting the full check.
            delay = min(5 * 2 ** attempt, 20)
            retry_after = error.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = max(delay, int(retry_after))
            error.close()
            time.sleep(delay)


def verify_pair(manifest, public="http://127.0.0.1:8798/live/", private="http://127.0.0.1:18767/birds/"):
    """Fail if either gateway serves a different release, including cached assets."""
    enhanced = []
    runtime_mode = False
    spectra = False
    for edition, base in (("public", public), ("private", private)):
        for name, expected in manifest["editions"][edition].items():
            status, data = read(base + name + "?v=" + expected[:16])
            if status != 200 or digest(data) != expected:
                raise RuntimeError("Stale " + edition + " dashboard: " + name)
            if name == "index.html":
                enhanced.append(b"data-enhanced-playback" in data)
                runtime_mode = runtime_mode or b"data-station-mode-support" in data
                spectra = spectra or b"data-recording-spectrum" in data
    # Schema 1 remains readable to verify the previous working rollback release.
    unified = manifest["schema"] == 2
    embedded = False
    if runtime_mode and unified:
        mode_path = "api/microphones/settings?station-mode=1"
        mode = json.loads(read(public + mode_path)[1])
        if mode != json.loads(read(private.removesuffix("birds/") + mode_path)[1]):
            raise RuntimeError("The online and local station modes differ.")
        embedded = mode.get("embedded", False)
    route = "api/microphones/all/day" if unified else "api/activity/day"
    from datetime import date, timedelta
    live = json.loads(read(public + route)[1])
    today = date.fromisoformat(live["today"])
    previous = (today - timedelta(days=1)).isoformat()
    history = json.loads(read(public + route + "?date=" + previous)[1])
    if history["date"] != previous or history["today"] != today.isoformat():
        raise RuntimeError("Public camera history ignored the selected date.")
    private_api = private.removesuffix("birds/") + ("api/microphones/all/day" if unified else "api/microphones/primary/day") + "?date=" + previous
    camera = json.loads(read(private_api)[1])
    if camera != history:
        raise RuntimeError("Public/private camera histories differ.")
    if unified:
        local_root = private.removesuffix("birds/")
        for path in ("api/microphones/stations", "api/microphones/all/register"):
            if json.loads(read(public + path)[1]) != json.loads(read(local_root + path)[1]):
                raise RuntimeError("The online proxy and local site returned different microphone data.")
    if all(enhanced):
        clip = next((row[3] for day in (live, history) for row in day.get("rows", []) if row[4]), None)
        if clip is not None:
            source, _, ident = str(clip).rpartition("/")
            camera_recording = f"api/microphones/{source or 'primary'}/recordings/{ident}"
            recording = camera_recording if unified else f"api/activity/recordings/{clip}"
            private_root = private.removesuffix("birds/")
            for base, route in ((public, recording), (private_root, camera_recording)):
                for mode in (("original",) if embedded else ("original", "enhanced")):
                    status, data = read(base + route + "?playback=" + mode, Range="bytes=0-255")
                    if status != 206 or (mode == "enhanced" and (data[:4] != b"RIFF" or data[8:12] != b"WAVE")):
                        raise RuntimeError("Camera " + mode + " playback failed verification.")
                    if spectra and not embedded:
                        status, data = read(base + route + "?spectrogram=1&playback=" + mode)
                        if status != 200 or data[:8] != b'\x89PNG\r\n\x1a\n':
                            raise RuntimeError(mode + " spectrogram failed verification.")
    return manifest["revision"]
