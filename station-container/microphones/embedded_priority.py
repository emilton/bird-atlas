"""Package embedded browsing priority and the Activity race fix without unrelated changes."""
import io
import json
from pathlib import Path
import tarfile

from dashboard_release import MANIFEST, REVISION, release_manifest
from navigation_loading import update_installed as navigation_update
from site_assets import portal_presence_support, station_mode_support

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def build(output, installed_release, origin):
    files, _ = navigation_update(installed_release)
    pages = files["private"]
    for name in pages:
        if name.endswith(".html"):
            page = REVISION.sub(b"", pages[name]).decode()
            if name == "clip.html":
                page = station_mode_support(page, hub=True, watch=False)
            pages[name] = portal_presence_support(page, hub=True).encode()
    pages["portal-presence.js"] = (ROOT / "activity-mockup/portal-presence.js").read_bytes()
    files = {"private": pages, "public": dict(pages)}
    manifest = release_manifest(files)
    payload = {"site/" + name: data for name, data in pages.items()}
    payload[MANIFEST] = (json.dumps(manifest, indent=2) + "\n").encode()
    replacements = {name:(HERE / name).read_bytes() for name in
                    ("server.py", "inputs.py", "browsing_priority.py", "install.py", "private.conf.in")}
    replacements["portal_presence.py"] = (ROOT / "station-lab/pi-kit/portal_presence.py").read_bytes()
    replacements["microphone-controls.conf.in"] = (ROOT / "public-bird-atlas/origin/microphone-controls.conf.in").read_bytes()
    replacements["live-locations.conf"] = (ROOT / "public-bird-atlas/origin/live-locations.conf").read_text().replace(
        "__PUBLIC_HOST__", origin.removeprefix("https://").rstrip("/")).encode()
    for path in installed_release.iterdir():
        if path.is_file() and path.name not in {MANIFEST, "private.conf", "public.conf"}:
            payload[path.name] = replacements.pop(path.name, path.read_bytes())
    payload.update(replacements)
    with tarfile.open(output, "w:gz") as archive:
        for name, data in payload.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(data), 0o644
            archive.addfile(entry, io.BytesIO(data))
    print(output)
