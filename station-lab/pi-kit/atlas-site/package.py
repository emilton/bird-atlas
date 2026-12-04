"""Build the Pi website installer directly from the field guide and station sources."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
DASHBOARD = HERE.parents[2] / "activity-mockup"
sys.path.insert(0, str(DASHBOARD))
from site_assets import activity_script, activity_styles, clip_page, clip_script, control_page, dashboard_features, guide_navigation, portal_presence_support, station_mode_support

OUT = HERE.parents[2] / "output"
BUNDLE = OUT / "bird-atlas-pi.pyz"
CATALOG = re.compile(r'<script type="application/json" id="catalog">(.*?)</script><script>(.*?)</script>', re.S)
CATALOG_READ = 'JSON.parse(document.getElementById("catalog").textContent)'


def shared_assets(page):
    style = re.search(r"<style>(.*?)</style>", page, re.S)
    script = CATALOG.search(page)
    if not style or not script or script[2].count(CATALOG_READ) != 1:
        raise ValueError("Unexpected field guide template; rebuild and verify the offline bundle")
    replacements = {}
    files = {}
    for ext, original, body in (("css", style[0], style[1]),
                                ("js", script[0], script[2].replace(CATALOG_READ, script[1]).replace("(?:chicago|boston)", "(?:chicago|boston|station)"))):
        data = body.encode()
        filename = "guide-" + sha256(data).hexdigest()[:16] + "." + ext
        files["site/atlas/" + filename] = data
        replacements[original] = (f'<link rel="stylesheet" href="@{filename}">' if ext == "css"
                                  else f'<script defer src="@{filename}"></script>')
    return files, replacements


def station_home(source, assets, *, embedded=False):
    page = (source / "index.html").read_text()
    if page.count("<body>") != 1 or page.count('src="sample.js"') != 1:
        raise ValueError("The station home template has changed")
    page = page.replace("<body>", '<body data-source="station" data-atlas="atlas/">')
    page = page.replace('  <link rel="stylesheet" href="../field-guide/assets/mast.css">\n', "")
    page = page.replace('src="sample.js"', 'src="station-feed.js"')
    page = page.replace('  <script defer src="booper.js"></script>\n', "")
    page = page.replace('  <script defer src="../field-guide/dist/preview-portraits.js"></script>\n', "")
    page = page.replace('  <link rel="stylesheet" href="booper.css">\n', "")
    # The public CDN caches these paths. A changed asset needs a fresh URL in the HTML.
    for name, content in assets.items():
        version = sha256(content).hexdigest()[:16]
        page = page.replace(f'"{name}"', f'"{name}?v={version}"')
    page = page.replace("../field-guide/dist/index-chicago.html", "atlas/index.html")
    for name in ("settings", "status"):
        page = page.replace(f'href="{name}.html"', f'href="atlas/{name}.html"')
    page = page.replace('href="#chicago/', 'href="#station/')
    page = page.replace("Sample day</span>", "Connecting to station</span>")
    page = page.replace("Chicago local time</span>", "Station local time</span>")
    page = page.replace(">CDT</span>", "></span>")
    page = page.replace("explore the sample observations", "view station observations")
    page = page.replace("Sample observations use credited field recordings from the offline Bird Atlas.",
                        "Sightings and saved calls come from this station.")
    if embedded:
        page = page.replace('<body data-source="station"', '<body data-embedded data-source="station"')
        page = page.replace('<label class="station">', '<label class="station" hidden>')
    return page


def package(bundle, *, embedded=True):
    bundle.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=bundle.parent) as stage:
        dest = Path(stage) / bundle.name
        with ZipFile(OUT / "bird-atlas.zip") as source, ZipFile(dest, "w", ZIP_DEFLATED, compresslevel=5) as target:
            index = source.read("bird-atlas/index.html").decode()
            shared, replacements = shared_assets(index)
            for name, data in shared.items():
                target.writestr(name, data)
            species = json.loads(source.read("bird-atlas/articles.json"))["species"]
            legacy_photos = {f"species/images/{code}.jpg" for code in species}
            assets = {
                "activity.js": activity_script(species).encode(),
                "activity.css": activity_styles().encode(),
                "clip.js": clip_script().encode(),
                "clip.css": (DASHBOARD / "clip.css").read_bytes(),
                "portal-presence.js": (DASHBOARD / "portal-presence.js").read_bytes(),
                "station-feed.js": (HERE / "station-feed.js").read_bytes(),
            }
            home = station_home(DASHBOARD, assets, embedded=embedded).replace('<body ', '<body data-enhanced-playback ', 1)
            target.writestr("site/index.html", portal_presence_support(station_mode_support(home, embedded=embedded), embedded=embedded))
            target.writestr("site/clip.html", portal_presence_support(clip_page(assets, embedded=embedded), embedded=embedded))
            for name, content in assets.items():
                target.writestr("site/" + name, content)
            for name in ("station_activity.py", "activity-species.json", "detector_settings.py", "screen_preview.py", "station_status.py", "retention.py", "station_mode.py", "portal_presence.py", "portal_priority.py"):
                target.write(HERE.parent / name, name)
            target.write(HERE.parent / "peripherals/bird-atlas-portal-priority@.service", "bird-atlas-portal-priority@.service")
            target.write(HERE.parents[2] / "station-container/microphones/playback.py", "playback.py")
            target.write(DASHBOARD / "detector-birds.json", "detector-birds.json")
            for path in sorted((DASHBOARD / "assets").iterdir()):
                if path.is_file() and not path.name.startswith("."):
                    target.write(path, "site/assets/" + path.name)
            for name in ("settings", "status"):
                page = control_page(name)
                page = page.replace("#chicago/", "#station/").replace('href="index-chicago.html"', 'href="index.html"')
                page = page.replace('data-device="preview"', 'data-device="connected"')
                page = page.replace('[hidden],html[data-device=connected] .atlas-nav', '[hidden]')
                target.writestr(f"site/atlas/{name}.html", portal_presence_support(station_mode_support(page, embedded=embedded), embedded=embedded))
            for member in source.infolist():
                path = PurePosixPath(member.filename).relative_to("bird-atlas")
                if str(path) in legacy_photos:
                    continue
                data = source.read(member)
                if path.suffix == ".html":
                    page = guide_navigation(data.decode(), path, "station")
                    prefix = "../" * (len(path.parts) - 1)
                    for original, template in replacements.items():
                        if page.count(original) != 1:
                            raise ValueError(f"{path} has a different stylesheet or search catalog")
                        page = page.replace(original, template.replace("@", prefix))
                    data = portal_presence_support(station_mode_support(page.replace('preload="metadata"', 'preload="none"'), embedded=embedded), embedded=embedded).encode()
                target.writestr("site/atlas/" + str(path), data)
            target.write(HERE / "server.py", "server.py")
            target.write(HERE / "install.py", "__main__.py")
        with ZipFile(dest) as completed:
            if completed.testzip() is not None:
                raise ValueError("Pi bundle failed its integrity check")
        with dest.open("rb") as stream:
            digest = sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        checksum = dest.with_suffix(".pyz.sha256")
        checksum.write_text(f"{digest.hexdigest()}  {bundle.name}\n")
        dest.replace(bundle)
        checksum.replace(bundle.with_suffix(".pyz.sha256"))
        print(f"{bundle} ({bundle.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=BUNDLE)
    parser.add_argument("--embedded", action=argparse.BooleanOptionalAction, default=True,
                        help="start in embedded mode; saved Settings can change it (default: enabled for Pi)")
    args = parser.parse_args()
    package(args.output, embedded=args.embedded)
