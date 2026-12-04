"""Assemble the portable Compose project and shared station website for transfer."""
import argparse
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys
import tarfile
import tempfile

from check_bundle import OLED_FILES, PACKS, STATION_FILES, check_bundle, read_markers

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KIT = ROOT / "station-lab/pi-kit"
OUT = ROOT / "output"


class MissingGuideBuild(RuntimeError):
    pass


def prepare_guide():
    """Reuse a prepared archive, or validate an already-built guide before archiving."""
    if (OUT / "bird-atlas.zip").is_file():
        return
    commands = ("From the repository root, run:\n"
                "  python3 -B field-guide/build.py\n"
                "  python3 -B field-guide/verify.py --archive\n"
                "Then rerun python3 -B station-container/package.py.")
    required = [ROOT / "field-guide/dist" / name for name in ("index.html", "articles.json", "credits.json")]
    if any(not path.is_file() for path in required):
        raise MissingGuideBuild("The generated field guide is missing.\n" + commands)
    try:
        subprocess.run([sys.executable, "-B", ROOT / "field-guide/verify.py", "--archive"], check=True)
    except subprocess.CalledProcessError as error:
        raise MissingGuideBuild("The generated field guide did not pass verification.\n" + commands) from error


def package():
    markers = read_markers(os.environ.get("BIRD_ATLAS_PRIVATE_MARKERS"))
    prepare_guide()
    OUT.mkdir(exist_ok=True)
    files = {name: HERE / name for name in STATION_FILES}
    files["gateway/live-locations.conf"] = ROOT / "public-bird-atlas/origin/live-locations.conf"
    files.update({"recorder_config.py": KIT / "recorder_config.py",
                  "labels.txt": ROOT / "birdnet-go/internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt"})
    for name in OLED_FILES:
        files["station-oled/" + name] = ROOT / "station-oled" / name
    for p in [ROOT / "bird-emoji/credits.json", *(ROOT / "bird-emoji/oled").glob("*-32.png"),
              *(ROOT / "regional-packs" / pack / "species.json" for pack in PACKS)]:
        files[str(p.relative_to(ROOT))] = p
    dest = OUT / "bird-atlas-station.tar"
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        site = Path(tmp) / "bird-atlas-home.pyz"
        subprocess.run([sys.executable, "-B", KIT / "atlas-site/package.py", "--no-embedded", "--output", site], check=True)
        files["site.pyz"] = site
        archive = Path(tmp) / dest.name
        with tarfile.open(archive, "w", dereference=True) as tar:
            for name, path in sorted(files.items()):
                info = tar.gettarinfo(str(path), arcname="bird-atlas-station/" + name)
                # Installation uses the receiving user's account. Strip the build host's identity.
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with path.open("rb") as source:
                    tar.addfile(info, source)
        check_bundle(archive, markers)
        digest = sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        tar_checksum = Path(tmp) / (dest.name + ".sha256")
        tar_checksum.write_text(f"{digest.hexdigest()}  {dest.name}\n")
        site.replace(OUT / site.name)
        checksum = site.with_suffix(".pyz.sha256")
        checksum.replace(OUT / checksum.name)
        archive.replace(dest)
        tar_checksum.replace(OUT / tar_checksum.name)
    print(dest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog="Build order: field-guide/build.py, field-guide/verify.py --archive, then this packager.")
    parser.parse_args(argv)
    try:
        package()
    except MissingGuideBuild as error:
        parser.exit(2, str(error) + "\n")


if __name__ == "__main__":
    main()
