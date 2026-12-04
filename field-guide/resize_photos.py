"""Create compact article JPEGs, preserving credited inputs for later resizing.

Requires Pillow. Run from the repository with Python 3; the ordinary atlas
build remains offline and does not need Pillow.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile

from PIL import Image, ImageCms, ImageOps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WIDTH = 640
QUALITY = 85


def resize():
    manifest = HERE / "data/article-photos.json"
    original = manifest.read_bytes()
    photos = json.loads(original)
    masters = ROOT / "output/wiki-photo-masters"
    masters.mkdir(parents=True, exist_ok=True)
    backup = masters / ("manifest-" + hashlib.sha256(original).hexdigest()[:16] + ".json")
    if not backup.exists():
        backup.write_bytes(original)
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    before = after = changed = 0
    with tempfile.TemporaryDirectory(dir=masters) as temp:
        staged = Path(temp)
        for code, record in photos.items():
            path = HERE / "media/photos" / (code + ".jpg")
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != record["sha256"]:
                raise ValueError(f"Photo checksum mismatch for {code}")
            before += len(content)
            if record["width"] == WIDTH:
                after += len(content)
                continue
            master = masters / f'{code}-{record["sha256"][:16]}.jpg'
            if not master.exists():
                shutil.copyfile(path, master)
            with Image.open(master) as source:
                image = ImageOps.exif_transpose(source)
                if image.width < WIDTH:
                    raise ValueError(f"Refusing to upscale {code}")
                input_width, input_height = image.size
                profile = source.info.get("icc_profile")
                if profile:
                    image = ImageCms.profileToProfile(
                        image, ImageCms.ImageCmsProfile(io.BytesIO(profile)), srgb, outputMode="RGB")
                else:
                    image = image.convert("RGB")
                height = round(WIDTH * input_height / input_width)
                image = image.resize((WIDTH, height), Image.Resampling.LANCZOS)
                target = staged / path.name
                image.save(target, "JPEG", quality=QUALITY, optimize=True, progressive=True,
                           subsampling=2, icc_profile=srgb.tobytes())
            content = target.read_bytes()
            record.update(inputSHA256=record["sha256"], inputWidth=input_width, inputHeight=input_height,
                          width=WIDTH, height=height, sha256=hashlib.sha256(content).hexdigest(),
                          processing=f"Resized proportionally to {WIDTH} pixels wide; progressive JPEG, quality {QUALITY}.")
            after += len(content)
            changed += 1
        for path in staged.iterdir():
            os.replace(path, HERE / "media/photos" / path.name)
        updated = staged / "article-photos.json"
        updated.write_text(json.dumps(photos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(updated, manifest)
    print(f"Resized {changed} photos to {WIDTH}px wide: {before:,} → {after:,} bytes "
          f"({(1 - after / before) * 100:.1f}% smaller). Originals: {masters}")


if __name__ == "__main__":
    resize()
