"""Assemble the portable Compose project and shared station website for transfer."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KIT = ROOT / "station-lab/pi-kit"
OUT = ROOT / "output"


def package():
    OUT.mkdir(exist_ok=True)
    if not (OUT / "bird-atlas.zip").is_file():
        subprocess.run([sys.executable, "-B", ROOT / "field-guide/verify.py", "--archive"], check=True)
    files = {p.name: p for p in [HERE / "Dockerfile", HERE / ".dockerignore", HERE / "README.md", HERE / "MAC.md",
                                 HERE / "recorder.py", HERE / "verify.py", HERE / "build.json", *HERE.glob("compose*.yaml")]}
    files.update({f"native/{p.name}": p for p in (HERE / "native").iterdir() if p.is_file()})
    files.update({f"gateway/{p.name}": p for p in (HERE / "gateway").iterdir() if p.is_file()})
    files["gateway/live-locations.conf"] = ROOT / "public-bird-atlas/origin/live-locations.conf"
    files.update({"recorder_config.py": KIT / "recorder_config.py",
                  "labels.txt": ROOT / "birdnet-go/internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt"})
    for name in ("station.py", "display.py", "pixel_font.py", "wifi.py", "screen_preview.py", "spectrogram.py", "panel_present.py"):
        files["station-oled/" + name] = ROOT / "station-oled" / name
    for p in [ROOT / "bird-emoji/credits.json", *(ROOT / "bird-emoji/oled").glob("*-32.png"),
              *(ROOT / "regional-packs").glob("*/species.json")]:
        files[str(p.relative_to(ROOT))] = p
    dest = OUT / "bird-atlas-station.tar"
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        site = Path(tmp) / "bird-atlas-pi.pyz"
        subprocess.run([sys.executable, "-B", KIT / "atlas-site/package.py", "--output", site], check=True)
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


if __name__ == "__main__":
    package()
