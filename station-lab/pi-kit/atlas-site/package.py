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
from site_assets import MAST, activity_script, control_page, guide_navigation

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


def station_home(source, assets):
    page = (source / "index.html").read_text()
    if page.count("<body>") != 1 or page.count('src="sample.js"') != 1:
        raise ValueError("The station home template has changed")
    page = page.replace("<body>", '<body data-source="station" data-atlas="atlas/">')
    page = page.replace('  <link rel="stylesheet" href="../field-guide/assets/mast.css">\n', "")
    page = page.replace('src="sample.js"', 'src="station-feed.js"')
    page = page.replace('  <script defer src="booper.js"></script>\n', "")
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
    return page


def package(bundle):
    bundle.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=bundle.parent) as stage:
        dest = Path(stage) / bundle.name
        with ZipFile(OUT / "bird-atlas.zip") as source, ZipFile(dest, "w", ZIP_DEFLATED, compresslevel=5) as target:
            index = source.read("bird-atlas/index.html").decode()
            shared, replacements = shared_assets(index)
            for name, data in shared.items():
                target.writestr(name, data)
            species = json.loads(source.read("bird-atlas/articles.json"))["species"]
            assets = {
                "activity.js": activity_script(species).encode(),
                "activity.css": (MAST + (DASHBOARD / "activity.css").read_text()).encode(),
                "station-feed.js": (HERE / "station-feed.js").read_bytes(),
            }
            target.writestr("site/index.html", station_home(DASHBOARD, assets))
            for name, content in assets.items():
                target.writestr("site/" + name, content)
            for name in ("station_activity.py", "activity-species.json", "detector_settings.py", "screen_preview.py", "station_status.py", "retention.py"):
                target.write(HERE.parent / name, name)
            target.write(DASHBOARD / "detector-birds.json", "detector-birds.json")
            for path in sorted((DASHBOARD / "assets").iterdir()):
                if path.is_file() and not path.name.startswith("."):
                    target.write(path, "site/assets/" + path.name)
            for name in ("settings", "status"):
                page = control_page(name)
                page = page.replace("#chicago/", "#station/").replace('href="index-chicago.html"', 'href="index.html"')
                page = page.replace('data-device="preview"', 'data-device="connected"')
                page = page.replace('[hidden],html[data-device=connected] .atlas-nav', '[hidden]')
                target.writestr(f"site/atlas/{name}.html", page)
            for member in source.infolist():
                path = PurePosixPath(member.filename).relative_to("bird-atlas")
                data = source.read(member)
                if path.suffix == ".html":
                    page = guide_navigation(data.decode(), path, "station")
                    prefix = "../" * (len(path.parts) - 1)
                    for original, template in replacements.items():
                        if page.count(original) != 1:
                            raise ValueError(f"{path} has a different stylesheet or search catalog")
                        page = page.replace(original, template.replace("@", prefix))
                    data = page.replace('preload="metadata"', 'preload="none"').encode()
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
    package(parser.parse_args().output)
