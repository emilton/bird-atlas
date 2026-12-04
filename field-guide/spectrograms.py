"""Pre-render each credited field recording; require FFmpeg only when audio changes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "station-container/microphones"))
from playback import MAX_SECONDS, SPECTROGRAM_SIZE, SPECTROGRAM_VERSION, render_spectrogram


def generate(ffmpeg="ffmpeg"):
    records = json.loads((HERE / "data/audio.json").read_text())
    manifest = HERE / "data/spectrograms.json"
    previous = json.loads(manifest.read_text()) if manifest.exists() else {}
    destination = HERE / "media/spectrograms"
    destination.mkdir(parents=True, exist_ok=True)
    result = {}
    for index, (code, record) in enumerate(records.items(), 1):
        original = HERE / "media" / record["path"]
        digest = sha256(original.read_bytes()).hexdigest()
        if digest != record["sha256"] or not 0 < record["durationSeconds"] <= MAX_SECONDS:
            raise ValueError(f"Invalid source recording: {code}")
        name = f"{code}-{digest[:16]}-v{SPECTROGRAM_VERSION}.png"
        image = destination / name
        old = previous.get(code, {})
        if (old.get("sourceSha256") != digest or old.get("version") != SPECTROGRAM_VERSION
                or not image.is_file() or sha256(image.read_bytes()).hexdigest() != old.get("sha256")):
            render_spectrogram(original, image, ffmpeg)
        result[code] = {"path": "spectrograms/" + name, "sourceSha256": digest,
                        "sha256": sha256(image.read_bytes()).hexdigest(),
                        "version": SPECTROGRAM_VERSION, "width": SPECTROGRAM_SIZE[0],
                        "height": SPECTROGRAM_SIZE[1]}
        if index % 20 == 0:
            print(f"Rendered/checked {index}/{len(records)} field recordings", flush=True)
    temporary = manifest.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2) + "\n")
    temporary.replace(manifest)
    print(f"Ready: {len(result)} whole-clip monochrome spectrograms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="path to the FFmpeg executable")
    generate(parser.parse_args().ffmpeg)
