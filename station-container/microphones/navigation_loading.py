"""Package the Activity navigation fix against a verified installed website."""
from hashlib import sha256
import io
import json
import tarfile

from dashboard_release import MANIFEST, REVISION, release_manifest, validate_release


def update_installed(root):
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    expected = previous["editions"]["private"]
    pages = {name: REVISION.sub(b"", (root / "site" / name).read_bytes())
             if name.endswith(".html") else (root / "site" / name).read_bytes()
             for name in expected}

    def replace(name, old, new):
        text = pages[name].decode()
        if old not in text and text.count(new) == 1:
            return
        if text.count(old) != 1:
            raise ValueError("Review the installed navigation template: " + name)
        pages[name] = text.replace(old, new).encode()

    replace("activity.js", '  setRecording(chosen || featuredRecording(rows), !chosen);\n  drawLog();\n}',
            '  setRecording(chosen || featuredRecording(rows), !chosen);\n  drawLog();\n'
            '  if (onPi && modeChanged && !refresh) requestStationRefresh();\n}')
    replace("activity.js", '  (window.birdAtlasMode?.ready || Promise.resolve()).then(() => {\n'
            '    if (window.birdAtlasMode) applyStationMode(window.birdAtlasMode.read());\n'
            '    if (location.hash === "#booper") readView();\n    startStationFeed();\n  });',
            '  if (window.birdAtlasMode) applyStationMode(window.birdAtlasMode.read());\n  startStationFeed();')
    replace("station-feed.js", 'async function refreshStation() {',
            'function requestStationRefresh() {\n  if (fetchingDay) refreshAfterCurrent = true;\n'
            '  else refreshStation();\n}\n\nasync function refreshStation(refreshInputs = true) {')
    replace("station-feed.js", '  const generation = stationGeneration;\n  try {\n    if (micDashboard) {',
            '  const generation = stationGeneration;\n  try {\n    if (micDashboard && refreshInputs) {')
    replace("station-feed.js", '    if (fetchingDay) refreshAfterCurrent = true;\n    else refreshStation();',
            '    requestStationRefresh();')
    replace("station-feed.js", '  if (!registerOpen && microphoneReady) refreshStation();',
            '  if (!registerOpen && microphoneReady) refreshStation(false);')
    for name in pages:
        if name.endswith(".html"):
            for asset in ("activity.js", "station-feed.js"):
                pages[name] = pages[name].replace((asset + "?v=" + expected[asset][:16]).encode(),
                    (asset + "?v=" + sha256(pages[asset]).hexdigest()[:16]).encode())
    files = {"private": pages, "public": dict(pages)}
    return files, release_manifest(files)


def build(output, installed_release):
    files, manifest = update_installed(installed_release)
    with tarfile.open(output, "w:gz") as tar:
        contents = {"site/" + name: data for name, data in files["private"].items()}
        contents[MANIFEST] = (json.dumps(manifest, indent=2) + "\n").encode()
        for name, data in contents.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(data), 0o644
            tar.addfile(entry, io.BytesIO(data))
        for path in sorted(installed_release.iterdir()):
            if path.is_file() and path.name not in {MANIFEST, "private.conf", "public.conf"}:
                tar.add(path, arcname=path.name)
    print(output)
