"""Render review sheets for the manually chosen wiki portrait focal points.

This renders diagnostic previews only. The website crops the original wiki
JPEG with object-fit, without generating or downloading a second photograph.
Requires Pillow; run with --output to select the review directory.
"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def portrait_script():
    """Bundle reviewed focal points with the exact photographs used by the wiki."""
    photos = json.loads((HERE / "data/article-photos.json").read_text())
    crops = json.loads((HERE / "data/preview-crops.json").read_text())
    if crops["schema"] != 1 or crops["photos"].keys() != photos.keys():
        raise ValueError("Every wiki photograph needs a reviewed preview focal point")
    catalog = {}
    for code, photo in photos.items():
        crop = crops["photos"][code]
        focus = crop["focus"]
        if (crop["sha256"] != photo["sha256"] or len(focus) != 2 or
                any(type(value) not in (int, float) or not 0 <= value <= 100 for value in focus)):
            raise ValueError("Review the preview crop for the current wiki photograph: " + code)
        catalog[code] = [f'species/images/{code}-{photo["sha256"][:16]}.jpg',
                         photo["width"], photo["height"], *focus]
    return ('// bird-atlas-portraits:start\n"use strict";\nconst birdAtlasPortraits = ' +
            json.dumps(catalog, separators=(",", ":")) + ';\n' +
            (HERE.parent / "activity-mockup/portraits.js").read_text() + '// bird-atlas-portraits:end\n')


def crop_box(width, height, focus, ratio):
    crop_width, crop_height = min(width, height * ratio), min(height, width / ratio)
    x = max(0, min(width - crop_width, focus[0] / 100 * width - crop_width * .5))
    y = max(0, min(height - crop_height, focus[1] / 100 * height - crop_height * .32))
    return x, y, x + crop_width, y + crop_height


def review(output):
    from PIL import Image, ImageDraw, ImageFont
    photos = json.loads((HERE / "data/article-photos.json").read_text())
    crops = json.loads((HERE / "data/preview-crops.json").read_text())["photos"]
    names = {b["code"]: b["commonName"] for region in ("chicago", "boston")
             for b in json.loads((HERE.parent / f"regional-packs/greater-{region}/species.json").read_text())["species"]}
    codes = sorted(photos, key=lambda code: names[code])
    assert photos.keys() == crops.keys()
    output.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default(size=14)
    sheets = []
    for start in range(0, len(codes), 30):
        count = min(30, len(codes) - start)
        sheet = Image.new("RGB", (1200, ((count + 4) // 5) * 320), "#f5f5ef")
        draw = ImageDraw.Draw(sheet)
        for index, code in enumerate(codes[start:start + 30]):
            photo, crop = photos[code], crops[code]
            source = HERE / "media/photos" / (code + ".jpg")
            assert hashlib.sha256(source.read_bytes()).hexdigest() == photo["sha256"] == crop["sha256"], code
            x, y = index % 5 * 240, index // 5 * 320
            draw.text((x + 4, y + 3), f"{start + index + 1:03} {code} {names[code]}", font=font, fill="#162e24")
            with Image.open(source) as image:
                for label, width, height, offset in (("wide", 232, 86, 25), ("card", 232, 116, 117)):
                    preview = image.resize((width, height), Image.Resampling.LANCZOS,
                                           box=crop_box(*image.size, crop["focus"], width / height))
                    sheet.paste(preview, (x + 4, y + offset))
                mobile = image.resize((104, 78), Image.Resampling.LANCZOS,
                                      box=crop_box(*image.size, crop["focus"], 4 / 3))
                sheet.paste(mobile, (x + 4, y + 239))
            draw.text((x + 114, y + 250), f'Face {crop["focus"]}', font=font, fill="#162e24")
        filename = f"previews-{start // 30 + 1:02}.jpg"
        sheet.save(output / filename, quality=91)
        sheets.append(filename)
    links = "".join(f'<p><a href="{name}"><img src="{name}" style="width:100%;height:auto"></a></p>' for name in sheets)
    (output / "index.html").write_text('<!doctype html><meta charset="utf-8"><title>Bird Atlas preview crop review</title>'
        '<style>body{max-width:1200px;margin:2rem auto;font:16px system-ui;background:#f5f5ef;color:#162e24}</style>'
        f'<h1>Bird Atlas preview crop review</h1><p>All {len(codes)} wiki photos, individually reviewed. Each tile shows a wide preview, a regular card, and a taller crop. The browser applies these crops to the unchanged wiki photograph.</p>' + links)
    print(f"Rendered {len(codes)} reviewed portraits at three aspect ratios: {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE.parent / "output/preview-crop-review")
    review(parser.parse_args().output)
