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
from site_assets import activity_script, activity_styles, clip_page, clip_script, control_page, guide_navigation, portrait_script, public_origin_attribute, station_mode_support
from package import station_home, shared_assets
from dashboard_release import EDITIONS, MANIFEST, REVISION, release_manifest, validate_release
from share_previews import add_previews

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
    media["assets/ios-alerts-example.jpg"] = (HERE / "ios-alerts-example.jpg").read_bytes()

    def version_media(text):
        for name, data in media.items():
            text = text.replace(name, name + "?v=" + sha256(data).hexdigest()[:16])
        return text

    shared = {"push.js": phone_template("push.js", origin), "push-sw.js": (HERE / "push-sw.js").read_bytes()}
    shared.update({"activity.js": version_media(activity_script(species)).encode(),
              "activity.css": version_media(activity_styles()).encode(),
              "portal-presence.js": (dashboard / "portal-presence.js").read_bytes(),
              "clip.js": clip_script().encode(),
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
        add_previews(pages, species, share_origin)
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
        for path in filter(None, paths):
            if "atlas/" + path not in pages:
                raise ValueError("Missing bundled guide media: " + path)


def preview_installed_dashboard(root, species):
    """Update portrait selection without republishing unrelated installed code."""
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    pages = {name: REVISION.sub(b"", (root / "site" / name).read_bytes())
             if name.endswith(".html") else (root / "site" / name).read_bytes()
             for name in previous["editions"]["private"]}
    for code, bird in species.items():
        photo = "atlas/" + bird["photo"]
        if photo not in pages or ('images/' + Path(photo).name).encode() not in pages["atlas/species/" + code + ".html"]:
            raise ValueError("Installed wiki photograph differs; review before deploying: " + code)

    def replace(name, old, new):
        data = pages[name].decode()
        if old not in data and data.count(new) == 1:
            return
        if data.count(old) != 1:
            raise ValueError("Installed portrait template changed: " + name)
        pages[name] = data.replace(old, new).encode()

    replace("activity.js", 'const {photo, audio: credit} = bird;', 'const {audio: credit} = bird;')
    replace("activity.js", '$("photo").src = atlas + photo.path;', 'setBirdPortrait($("photo"), code, atlas);')
    replace("activity.js", '  const photoLicense = photo.licenseURL.includes("/zero/") ? "CC0" : photo.licenseAsListed;\n'
            '  photoCredit.append("Photo · ", link(photo.photographer, photo.source), " · ", link(photoLicense, photo.licenseURL), ".");',
            '  photoCredit.append(link("Photo and credits in the species guide", articlePath(code)));')
    replace("station-feed.js", '$("photo").src = atlas + "species/images/" + encodeURIComponent(bird.guide) + ".jpg";',
            'setBirdPortrait($("photo"), bird.guide, atlas);')
    replace("clip.js", '      $("clip-photo").src = atlas + "species/images/" + encodeURIComponent(guide) + ".jpg";\n'
            '      $("clip-photo").hidden = false;\n      $("shared-recording").classList.remove("no-photo");',
            '      const hasPhoto = setBirdPortrait($("clip-photo"), guide, atlas);\n'
            '      $("shared-recording").classList.toggle("no-photo", !hasPhoto);')
    for name in ("activity.js", "clip.js"):
        body = re.sub(rb'// bird-atlas-portraits:start\n.*?// bird-atlas-portraits:end\n\s*', b'', pages[name], flags=re.S)
        pages[name] = portrait_script().encode() + b"\n" + body
    replace("activity.css", 'object-position: center 12%', 'object-position: center')
    replace("clip.css", 'object-position:center 35%', 'object-position:center')
    # Each entry point must request the new content versions through the proxy.
    changed = ("activity.js", "station-feed.js", "clip.js", "activity.css", "clip.css")
    for name, data in list(pages.items()):
        if name.endswith(".html"):
            for asset in changed:
                old_version = previous["editions"]["private"][asset][:16]
                data = data.replace((asset + "?v=" + old_version).encode(),
                                    (asset + "?v=" + sha256(pages[asset]).hexdigest()[:16]).encode())
            pages[name] = data
    files = {"private": pages, "public": dict(pages)}
    verify_guide_media(files, species)
    return files, release_manifest(files)


def sharing_installed_dashboard(root, species, origin):
    """Change link previews while preserving the verified installed website."""
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    pages = {name: REVISION.sub(b"", (root / "site" / name).read_bytes())
             if name.endswith(".html") else (root / "site" / name).read_bytes()
             for name in previous["editions"]["private"]}
    # Copy link and Safari's Share menu must publish the same photo identity.
    old = '    url.searchParams.set("clip", source === "station" ? id : source + "/" + id);'
    new = old + '\n    window.birdAtlasSharePreview?.apply(url);'
    clip = pages["clip.js"].decode()
    if new not in clip:
        if clip.count(old) != 1:
            raise ValueError("Installed clip sharing template changed")
        pages["clip.js"] = clip.replace(old, new).encode()
    for name, content in list(pages.items()):
        if name.endswith(".html"):
            pages[name] = content.replace(("clip.js?v=" + previous["editions"]["private"]["clip.js"][:16]).encode(),
                                          ("clip.js?v=" + sha256(pages["clip.js"]).hexdigest()[:16]).encode())
    add_previews(pages, species, None if origin == UNCONFIGURED_ORIGIN else origin)
    files = {"private": pages, "public": dict(pages)}
    return files, release_manifest(files)


def build(output, installed_release=None, *, phone_icon_only=False, preview_crops_only=False, sharing_only=False, origin=None):
    origin = public_origin(origin)
    if phone_icon_only and not installed_release:
        raise ValueError("An installed release snapshot is required for a phone-icon-only update")
    if preview_crops_only and (not installed_release or phone_icon_only):
        raise ValueError("Preview crops require an installed snapshot and cannot be combined with a phone-icon update")
    if sharing_only and (not installed_release or phone_icon_only or preview_crops_only):
        raise ValueError("Sharing updates require an installed snapshot and cannot be combined with other partial updates")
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
        if sharing_only:
            files, manifest = sharing_installed_dashboard(installed_release, species, origin)
        elif phone_icon_only:
            previous = validate_release(installed_release)
            pages = {name: REVISION.sub(b"", (installed_release / "site" / name).read_bytes())
                     if name.endswith(".html") else (installed_release / "site" / name).read_bytes()
                     for name in previous["editions"]["private"]}
            phone_identity(pages)
            files = {"private": pages, "public": dict(pages)}
            manifest = release_manifest(files)
        elif preview_crops_only:
            files, manifest = preview_installed_dashboard(installed_release, species)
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
                        if sharing_only and path.name in {"install.py", "share_previews.py"}:
                            continue
                        tar.add(path, arcname=path.name)
                if sharing_only:
                    for name in ("install.py", "share_previews.py"):
                        tar.add(HERE / name, arcname=name)
                print(output)
                return
            rules = (ROOT / "public-bird-atlas/origin/live-locations.conf").read_text()
            (dest / "live-locations.conf").write_text(rules.replace("__PUBLIC_HOST__", urlsplit(origin).netloc))
            tar.add(dest / "live-locations.conf", arcname="live-locations.conf")
            tar.add(ROOT / "public-bird-atlas/origin/microphone-controls.conf.in", arcname="microphone-controls.conf.in")
            tar.add(ROOT / "station-container/gateway/render.py", arcname="gateway-render.py")
            tar.add(ROOT / "station-container/release_retention.py", arcname="release_retention.py")
            for shared in ("station_activity.py", "activity-species.json", "station_mode.py", "portal_presence.py"):
                tar.add(ROOT / "station-lab/pi-kit" / shared, arcname=shared)
            for name in ("install.py", "server.py", "inputs.py", "activity.py", "matches.py", "retain.py", "playback.py", "browsing_priority.py",
                         "compose.yaml.in", "private.conf.in", "dashboard_release.py", "share_previews.py", "push.py", "push_install.py", "push-requirements.txt"):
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
    parser.add_argument("--preview-crops-only", action="store_true",
                        help="update only the installed preview photo sources, focal points and asset versions")
    parser.add_argument("--sharing-only", action="store_true",
                        help="update only sharing metadata and copied URLs in the supplied installed snapshot")
    parser.add_argument("--public-origin", help="this station's HTTPS origin; defaults to BIRD_ATLAS_PUBLIC_ORIGIN, or disables phone setup")
    parser.add_argument("--calling-only", action="store_true",
                        help="update game loading while preserving the installed site and backend")
    parser.add_argument("--navigation-only", action="store_true",
                        help="fix Activity loading when navigating while preserving the installed site and backend")
    parser.add_argument("--media-cleanup-only", action="store_true",
                        help="remove unused legacy thumbnails from the verified installed website")
    parser.add_argument("--embedded-priority-only", action="store_true",
                        help="add embedded browsing priority and navigation fixes to a verified installed release")
    args = parser.parse_args()
    if args.embedded_priority_only:
        if not args.installed_release or any(value for key, value in vars(args).items()
                                             if key.endswith('_only') and key != 'embedded_priority_only'):
            parser.error("An embedded-priority update requires an installed release and cannot combine update modes")
        from embedded_priority import build as build_priority
        build_priority(args.output, args.installed_release, public_origin(args.public_origin))
        raise SystemExit(0)
    if args.media_cleanup_only:
        if not args.installed_release or any(value for key, value in vars(args).items()
                                             if key.endswith('_only') and key != 'media_cleanup_only'):
            parser.error("A media cleanup requires an installed release and cannot combine update modes")
        from media_cleanup import build as build_media_cleanup
        build_media_cleanup(args.output, args.installed_release)
        raise SystemExit(0)
    if args.navigation_only:
        if not args.installed_release or any(value for key, value in vars(args).items()
                                             if key.endswith('_only') and key != 'navigation_only'):
            parser.error("A navigation-only update requires an installed release and cannot combine update modes")
        from navigation_loading import build as build_navigation
        build_navigation(args.output, args.installed_release)
        raise SystemExit(0)
    if args.calling_only:
        if not args.installed_release or any(value for key, value in vars(args).items()
                                             if key.endswith('_only') and key != 'calling_only'):
            parser.error("A calling-only update requires an installed release and cannot combine update modes")
        from calling_loading import build as build_calling
        build_calling(args.output, args.installed_release)
        raise SystemExit(0)
    try:
        origin = public_origin(args.public_origin)
    except ValueError as error:
        parser.error(str(error))
    build(args.output, args.installed_release, phone_icon_only=args.phone_icon_only,
          preview_crops_only=args.preview_crops_only, sharing_only=args.sharing_only, origin=origin)
