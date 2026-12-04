"""Build the home station's one website, served locally and through the online proxy."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
from zipfile import ZipFile
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "activity-mockup"))
sys.path.insert(0, str(ROOT / "station-lab/pi-kit/atlas-site"))
from site_assets import activity_script, activity_styles, clip_page, control_page, guide_navigation, public_origin_attribute, station_mode_support
from package import station_home, shared_assets
from dashboard_release import EDITIONS, MANIFEST, REVISION, release_manifest, validate_release

UNCONFIGURED_ORIGIN = "https://atlas.example.invalid"


def public_origin(value=None):
    """Accept an HTTPS origin, never credentials, paths or script/config syntax."""
    value = os.environ.get("BIRD_ATLAS_PUBLIC_ORIGIN", "") if value is None else value
    if not value:
        return UNCONFIGURED_ORIGIN
    try:
        if any(character.isspace() or ord(character) < 32 for character in value):
            raise ValueError
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
        valid_host = len(host) <= 253 and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                            for label in host.split("."))
        canonical = host + (":" + str(port) if port is not None else "")
        if (url.scheme != "https" or not valid_host or url.username is not None or url.password is not None or
                url.netloc.lower() != canonical.lower() or url.path not in ("", "/") or
                "?" in value or "#" in value or port == 0):
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("The public address must be an HTTPS origin without credentials, a path, query, or fragment.") from None
    return "https://" + host.lower() + (":" + str(port) if port not in (None, 443) else "")


def phone_template(name, origin):
    data = (HERE / name).read_text().replace("__PUBLIC_ORIGIN__", origin)
    if origin == UNCONFIGURED_ORIGIN:
        if name == "push.js":
            data = data.replace("Open online alert setup on this phone to enable notifications.",
                                "Phone alerts need this station’s own public HTTPS address. Configure it when building the website.")
            data = data.replace("if (onlineRow) onlineRow.hidden = location.origin === origin;",
                                "if (onlineRow) onlineRow.hidden = true;")
        elif name == "push-settings.html":
            data = data.replace('<span id="push-online-row">', '<span id="push-online-row" hidden>')
    return data.encode()


def phone_identity(pages):
    """Use the station's bird icon regardless of which page is saved on a phone."""
    icon = "/assets/norcar.png?v=" + sha256(pages["assets/norcar.png"]).hexdigest()[:16]
    pages["manifest.json"] = json.dumps({"id": "/", "name": "Bird Atlas", "short_name": "Bird Atlas",
        "start_url": "/#station/day", "scope": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#183c34",
        "icons": [{"src": icon, "sizes": "256x256", "type": "image/png", "purpose": "any"}]}).encode()
    tags = (f'<link rel="icon" type="image/png" sizes="256x256" href="{icon}">'
            f'<link rel="apple-touch-icon" sizes="256x256" href="{icon}">'
            '<link rel="manifest" href="/manifest.json">'
            '<meta name="application-name" content="Bird Atlas">'
            '<meta name="apple-mobile-web-app-title" content="Bird Atlas">'
            '<meta name="apple-mobile-web-app-capable" content="yes">')
    for name, data in list(pages.items()):
        if not name.endswith(".html"):
            continue
        page = data.decode()
        page = re.sub(r'<link\b(?=[^>]*\brel=[\"\'](?:icon|shortcut icon|apple-touch-icon|manifest)[\"\'])[^>]*>', '', page, flags=re.I)
        page = re.sub(r'<meta\b(?=[^>]*\bname=[\"\'](?:application-name|apple-mobile-web-app-title|apple-mobile-web-app-capable)[\"\'])[^>]*>', '', page, flags=re.I)
        pages[name] = page.replace('</head>', tags + '</head>').encode()


def dashboard_pair(species, guide_pages=None, *, origin=None):
    origin = public_origin(origin)
    dashboard = ROOT / "activity-mockup"
    media = {"assets/" + p.name: p.read_bytes() for p in sorted((dashboard / "assets").iterdir())
             if p.is_file() and not p.name.startswith(".")}

    def version_media(text):
        for name, data in media.items():
            text = text.replace(name, name + "?v=" + sha256(data).hexdigest()[:16])
        return text

    shared = {"push.js": phone_template("push.js", origin), "push-sw.js": (HERE / "push-sw.js").read_bytes()}
    shared.update({"activity.js": version_media(activity_script(species)).encode(),
              "activity.css": version_media(activity_styles()).encode(),
              "clip.js": (dashboard / "clip.js").read_bytes(),
              "clip.css": (dashboard / "clip.css").read_bytes(),
              "station-feed.js": (ROOT / "station-lab/pi-kit/atlas-site/station-feed.js").read_bytes()})
    files = {}
    for edition in ("private",):
        assets = dict(shared)
        if edition == "private":
            assets["station-feed.js"] = (HERE / "dashboard.js").read_bytes() + b"\n" + assets["station-feed.js"]
        home = version_media(station_home(dashboard, assets, embedded=False))
        if edition == "private":
            home = home.replace('<body data-source="station"', '<body data-microphones data-source="station"')
        home = home.replace('<body ', '<body data-enhanced-playback ', 1)
        push_head = '<script defer src="/push.js?v=' + sha256(shared["push.js"]).hexdigest()[:16] + '"></script>'
        home = station_mode_support(home, hub=True).replace('</head>', push_head + '</head>')
        share_origin = None if origin == UNCONFIGURED_ORIGIN else origin
        home = public_origin_attribute(home, share_origin)
        home = home.replace('<main id="main">', '<main id="main"><p id="star-status" role="status" aria-live="polite"></p>')
        pages = {**(guide_pages or {}), **media, **assets, "index.html": home.encode(),
                 "clip.html": clip_page(assets, hub=True, origin=share_origin).encode()}
        for name in ("settings", "status"):
            page = control_page(name).replace('data-device="preview"', 'data-device="connected"')
            page = page.replace('[hidden],html[data-device=connected] .atlas-nav', '[hidden]')
            page = page.replace("#chicago/", "#station/").replace('href="index-chicago.html"', 'href="index.html"')
            if edition == "private" and name == "settings":
                page = page.replace("<!--microphone-settings-->", (HERE / "settings.html").read_text())
                page = page.replace("<!--phone-alert-settings-->", phone_template("push-settings.html", origin).decode())
                page = page.replace("</body>", "<script>" + (HERE / "settings.js").read_text() + "</script></body>")
                page = page.replace('</head>', push_head + '</head>')
            pages["atlas/" + name + ".html"] = version_media(station_mode_support(page, hub=True)).encode()
        phone_identity(pages)
        files[edition] = pages
    files["public"] = dict(files["private"])
    return files, release_manifest(files)


def preserve_installed_dashboard(root, species, guide):
    """Replace wiki media without publishing unrelated dashboard/backend work."""
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    credits = json.loads(guide["atlas/credits.json"])
    pages = {}
    for name in previous["editions"]["private"]:
        data = (root / "site" / name).read_bytes()
        if name.endswith(".html"):
            page = REVISION.sub(b"", data).decode()
            def photo_url(match):
                code = match[2]
                if code not in species:
                    return match[0]
                return match[1] + Path(species[code]["photo"]).name + '"'
            page = re.sub(r'(src="[^"]*/)([a-z0-9]+)-[a-f0-9]{16}\.jpg"', photo_url, page)
            code = Path(name).stem
            if name.startswith("atlas/species/") and code in species:
                record = credits[code]["photo"]
                filename = re.escape(Path(record["path"]).name)
                image = r'<img\b[^>]*src="images/' + filename + r'"[^>]*>'
                linked_image = r'<a class="photo-link"[^>]*>' + image + r'</a>'
                source = guide[name].decode()
                match = re.search(linked_image, source)
                if not match:
                    raise ValueError("Expected a full-resolution photo link: " + name)
                existing = r'(?:<a class="photo-link"[^>]*>)?' + image + r'(?:</a>)?'
                page, count = re.subn(existing, lambda _: match[0], page)
                if count != 1:
                    raise ValueError("Expected one article photograph: " + name)
                if "Via Wikimedia Commons. Resized for this atlas." not in page:
                    page = page.replace("Via Wikimedia Commons.", "Via Wikimedia Commons. Resized for this atlas.")
            data = page.encode()
        pages[name] = data
    for name, data in guide.items():
        if name in {"atlas/articles.json", "atlas/credits.json"} or name.endswith(".jpg"):
            pages[name] = data
    files = {"private": pages, "public": dict(pages)}
    return files, release_manifest(files)


def verify_guide_media(files, species):
    """A complete home release must own its media instead of using a base fallback."""
    pages = files["private"]
    for code, bird in species.items():
        paths = [bird.get(key) for key in ("emoji", "photo", "recording")]
        paths.append((bird.get("nativeRange") or {}).get("path"))
        # The station recording card uses the small, stable portrait alias.
        paths.append("species/images/" + code + ".jpg")
        for path in filter(None, paths):
            if "atlas/" + path not in pages:
                raise ValueError("Missing bundled guide media: " + path)


def build(output, installed_release=None, *, phone_icon_only=False, origin=None):
    origin = public_origin(origin)
    if phone_icon_only and not installed_release:
        raise ValueError("An installed release snapshot is required for a phone-icon-only update")
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp)
        with ZipFile(ROOT / "output/bird-atlas.zip") as archive:
            species = json.loads(archive.read("bird-atlas/articles.json"))["species"]
            # The online proxy already serves /assets/*.png. Put the wiki's
            # bundled plots there too, keeping both addresses on the same site.
            spectra = {bird["spectrogram"]: "assets/field-" + Path(bird["spectrogram"]).name
                       for bird in species.values() if bird.get("spectrogram")}
            # Publish the navigation rename with the dashboards. The standalone
            # wiki archive and its device-independent content remain untouched.
            shared, replacements = shared_assets(archive.read("bird-atlas/index.html").decode())
            guide = {name.removeprefix("site/"): data for name, data in shared.items()}
            for name in archive.namelist():
                relative = str(Path(name).relative_to("bird-atlas"))
                if relative in spectra:
                    guide[spectra[relative]] = archive.read(name)
                    continue
                if not name.endswith(".html"):
                    data = archive.read(name)
                    if relative.endswith(".json"):
                        for original, destination in spectra.items():
                            data = data.replace(('"' + original + '"').encode(), ('"../' + destination + '"').encode())
                    guide["atlas/" + relative] = data
                    continue
                path = Path(name).relative_to("bird-atlas")
                page = guide_navigation(archive.read(name).decode(), path, "station")
                for original, destination in spectra.items():
                    page = page.replace('src="' + original.removeprefix("species/") + '"',
                                        'src="../../' + destination + '"')
                prefix = "../" * (len(path.parts) - 1)
                for original, template in replacements.items():
                    if page.count(original) != 1:
                        raise ValueError("Unexpected field-guide assets: " + str(path))
                    page = page.replace(original, template.replace("@", prefix))
                guide["atlas/" + str(path)] = station_mode_support(page.replace('preload="metadata"', 'preload="none"'), hub=True).encode()
        files, manifest = dashboard_pair(species, guide, origin=origin)
        if phone_icon_only:
            previous = validate_release(installed_release)
            pages = {name: REVISION.sub(b"", (installed_release / "site" / name).read_bytes())
                     if name.endswith(".html") else (installed_release / "site" / name).read_bytes()
                     for name in previous["editions"]["private"]}
            phone_identity(pages)
            files = {"private": pages, "public": dict(pages)}
            manifest = release_manifest(files)
        elif installed_release:
            files, manifest = preserve_installed_dashboard(installed_release, species, guide)
        else:
            verify_guide_media(files, species)
        for edition, directory in (("private", "site"),):
            for name, data in files[edition].items():
                path = dest / directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        (dest / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
        validate_release(dest)
        with tarfile.open(output, "w:gz") as tar:
            for directory in ("site",):
                tar.add(dest / directory, arcname=directory)
            tar.add(dest / MANIFEST, arcname=MANIFEST)
            if installed_release:
                for path in sorted(installed_release.iterdir()):
                    if path.is_file() and path.name not in {MANIFEST, "private.conf", "public.conf"}:
                        tar.add(path, arcname=path.name)
                print(output)
                return
            rules = (ROOT / "public-bird-atlas/origin/live-locations.conf").read_text()
            (dest / "live-locations.conf").write_text(rules.replace("__PUBLIC_HOST__", urlsplit(origin).netloc))
            tar.add(dest / "live-locations.conf", arcname="live-locations.conf")
            tar.add(ROOT / "public-bird-atlas/origin/microphone-controls.conf.in", arcname="microphone-controls.conf.in")
            tar.add(ROOT / "station-container/gateway/render.py", arcname="gateway-render.py")
            for shared in ("station_activity.py", "activity-species.json", "station_mode.py"):
                tar.add(ROOT / "station-lab/pi-kit" / shared, arcname=shared)
            for name in ("install.py", "server.py", "inputs.py", "activity.py", "matches.py", "retain.py", "playback.py",
                         "compose.yaml.in", "private.conf.in", "dashboard_release.py", "push.py", "push_install.py", "push-requirements.txt"):
                source = HERE / name
                if name in ("push.py", "push_install.py", "compose.yaml.in"):
                    source = dest / name
                    source.write_bytes(phone_template(name, origin))
                tar.add(source, arcname=name)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed-release", type=Path,
                        help="preserve a checked installed dashboard/backend snapshot for a photo-only update")
    parser.add_argument("--output", type=Path, default=ROOT / "output/bird-atlas-home-microphones.tar.gz")
    parser.add_argument("--phone-icon-only", action="store_true",
                        help="refresh only phone icon metadata in the supplied installed release snapshot")
    parser.add_argument("--public-origin", help="this station's HTTPS origin; defaults to BIRD_ATLAS_PUBLIC_ORIGIN, or disables phone setup")
    args = parser.parse_args()
    try:
        origin = public_origin(args.public_origin)
    except ValueError as error:
        parser.error(str(error))
    build(args.output, args.installed_release, phone_icon_only=args.phone_icon_only, origin=origin)
