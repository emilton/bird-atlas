"""Check a station installer against the release checkout that built it."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import tarfile
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "bird-atlas-station/"

# List configuration files individually so local overrides cannot enter a release.
STATION_FILES = (
    ".dockerignore", "Dockerfile", "MAC.md", "README.md", "build.json",
    "compose.yaml", "compose.alsa.yaml", "compose.oled.yaml", "recorder.py", "verify.py",
    "native/bird-atlas-station-display.service", "native/bird-atlas-station-profile.service",
    "native/bird-atlas-station-web.service", "native/birdnet-go-profile.conf",
    "gateway/bird-activity-demo.service", "gateway/bird-atlas-bookmark.service",
    "gateway/bird-atlas-link.service", "gateway/bird-atlas-tailscale.service",
    "gateway/private.nginx.conf.in", "gateway/public.nginx.conf.in", "gateway/render.py",
)
OLED_FILES = ("station.py", "display.py", "pixel_font.py", "wifi.py", "screen_preview.py",
              "spectrogram.py", "panel_present.py")
PACKS = ("greater-boston", "greater-chicago")


def read_markers(path):
    if path is None:
        return ()
    markers = tuple(line for line in Path(path).read_bytes().splitlines() if line.strip())
    if not markers:
        raise ValueError("the private marker file is empty")
    return markers


def check_contents(data, markers, name):
    if any(marker in data for marker in markers):
        raise ValueError(f"private marker found in {name!r}")


def check_site(stream, species, markers):
    fixed = {
        "__main__.py", "server.py", "station_activity.py", "activity-species.json",
        "detector_settings.py", "screen_preview.py", "station_status.py", "retention.py",
        "station_mode.py", "playback.py",
        "portal_presence.py", "portal_priority.py", "bird-atlas-portal-priority@.service",
        "detector-birds.json", "site/index.html", "site/activity.css", "site/activity.js",
        "site/clip.html", "site/clip.js", "site/clip.css",
        "site/portal-presence.js",
        "site/station-feed.js", "site/assets/artwork.txt", "site/assets/booper-woodland.png",
        "site/assets/oled-example.png",
    }
    fixed.update("site/atlas/" + name for name in (
        "README.txt", "about.html", "articles.json", "credits.json", "index.html",
        "index-boston.html", "index-chicago.html", "settings.html", "status.html", "preview-portraits.js"))
    for code in ("amegfi", "amerob", "bkcchi", "blujay", "dowwoo", "houfin", "moudov", "norcar", "rewbla", "whbnut"):
        for suffix in (".png", "-sound.png", "-sound-small.png"):
            fixed.add(f"site/assets/{code}{suffix}")
    base = "site/atlas/species/"
    audio = json.loads((ROOT / "field-guide/data/audio.json").read_text())
    recordings = {base + item["path"]: item["sha256"] for item in audio.values()}
    spectra = json.loads((ROOT / "field-guide/data/spectrograms.json").read_text())
    spectrograms = {base + item["path"]: item["sha256"] for code, item in spectra.items() if code in species}
    for code in species:
        fixed.update(base + name for name in (f"{code}.html", f"emoji/{code}.png",
                     f"emoji/{code}-32.png"))
    photos = json.loads((ROOT / "field-guide/data/article-photos.json").read_text())
    photographs = {f"{base}images/{code}-{photo['sha256'][:16]}.jpg": photo["sha256"]
                   for code, photo in photos.items()}
    fixed.update(photographs)

    with ZipFile(stream) as site:
        if site.comment:
            raise ValueError("unexpected website ZIP comment")
        seen = set()
        for member in site.infolist():
            name = member.filename
            kind = stat.S_IFMT(member.external_attr >> 16)
            if kind not in (0, stat.S_IFREG) or name in seen or member.extra or member.comment:
                raise ValueError(f"unexpected website ZIP metadata or duplicate: {name!r}")
            seen.add(name)
            if markers or name in recordings or name in spectrograms or name in photographs:
                data = site.read(member)
                check_contents(data, markers, name)
            if name in recordings:
                if sha256(data).hexdigest() != recordings[name]:
                    raise ValueError(f"recording differs from its credited source: {name!r}")
            elif name in spectrograms:
                if sha256(data).hexdigest() != spectrograms[name]:
                    raise ValueError(f"spectrogram differs from its catalogued image: {name!r}")
            elif name in photographs:
                if sha256(data).hexdigest() != photographs[name]:
                    raise ValueError(f"photograph differs from its catalogued image: {name!r}")
            elif name not in fixed:
                if re.fullmatch(r"site/atlas/guide-[0-9a-f]{16}\.(css|js)", name):
                    continue
                artwork = re.fullmatch(r"site/atlas/species/images/([a-z0-9]+)range-[0-9a-f]{16}\.jpg", name)
                if not artwork or artwork[1] not in species:
                    raise ValueError(f"unexpected website file: {name!r}")
        if "__main__.py" not in seen:
            raise ValueError("missing website installer entry point")


def check_bundle(path, markers=()):
    species = json.loads((ROOT / "bird-emoji/credits.json").read_text())
    expected = set(STATION_FILES) | {"site.pyz", "labels.txt", "recorder_config.py",
                                     "gateway/live-locations.conf", "bird-emoji/credits.json"}
    expected.update("station-oled/" + name for name in OLED_FILES)
    expected.update(f"regional-packs/{pack}/species.json" for pack in PACKS)
    expected.update(f"bird-emoji/oled/{code}-32.png" for code in species)
    with tarfile.open(path, "r:") as archive:
        seen = set()
        for member in archive:
            if (member.uid, member.gid, member.uname, member.gname) != (0, 0, "", ""):
                raise ValueError("installer contains build-host ownership metadata")
            if set(member.pax_headers) - {"mtime"}:
                raise ValueError("installer contains extra tar metadata")
            name = member.name.removeprefix(PREFIX)
            if not member.name.startswith(PREFIX) or name not in expected or name in seen or not member.isfile():
                raise ValueError(f"unexpected installer member: {member.name!r}")
            seen.add(name)
            if name == "site.pyz":
                with archive.extractfile(member) as stream:
                    check_site(stream, species, markers)
            elif markers:
                with archive.extractfile(member) as stream:
                    check_contents(stream.read(), markers, name)
        if seen != expected:
            raise ValueError(f"installer is missing {len(expected - seen)} expected files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--private-markers", type=Path, metavar="FILE",
                        help="check for exact byte strings, one per line, from a private file")
    args = parser.parse_args()
    try:
        check_bundle(args.archive, read_markers(args.private_markers))
    except (OSError, ValueError, tarfile.TarError, BadZipFile) as error:
        parser.exit(1, f"Installer check failed: {error}\n")
    print("Station installer passed the ownership, file list and recording checks.")
