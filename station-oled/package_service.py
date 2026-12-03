"""Package the OLED service, its native-size portraits and artwork credits for the Pi."""
from pathlib import Path
import tarfile


ROOT = Path(__file__).resolve().parent.parent


def build():
    output = ROOT / "output/station-oled/birdnet-oled.tar.gz"
    output.parent.mkdir(parents=True, exist_ok=True)
    files = [ROOT / "station-oled" / name for name in (
        "station.py", "display.py", "pixel_font.py", "wifi.py", "spectrogram.py", "screen_preview.py", "panel_present.py",
        "birdnet-oled@.service", "birdnet-oled.conf.example", "README.md",
    )]
    files.extend(sorted((ROOT / "bird-emoji/oled").glob("*-32.png")))
    files.extend(sorted((ROOT / "regional-packs").glob("*/species.json")))
    files.append(ROOT / "bird-emoji/credits.json")
    with tarfile.open(output, "w:gz") as archive:
        for source in files:
            archive.add(source, arcname=Path("birdnet-oled") / source.relative_to(ROOT))
    return output


if __name__ == "__main__":
    print(build())
