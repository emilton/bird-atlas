"""Build the atlas emoji's display assets, offline comparison gallery, and portable pack."""
import html
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image, ImageChops, ImageFilter

PACK = Path(__file__).resolve().parent
PROJECT = PACK.parent
sys.path.insert(0, str(PROJECT / "field-guide"))
from build import load_birds

# These first twelve have separately drawn, native-resolution pixel masters.
DRAWN = set("norcar bkcchi amewoo redcro ameavo whiibi razorb brnowl hoomer eargre belkin1 kineid".split())


def inline_color(portrait):
    """Sample color detail and silhouette coverage separately for a 32-pixel display."""
    size = (32, 32)
    area = portrait.resize(size, Image.Resampling.LANCZOS)
    # An odd 3× intermediate places a real sample at the center of each output pixel.
    fine = portrait.resize((96, 96), Image.Resampling.LANCZOS)
    centers = fine.resize(size, Image.Resampling.NEAREST)
    coverage = area.getchannel("A")
    weight = ImageChops.darker(coverage, centers.getchannel("A")).point(lambda a: round(.7 * a))
    color = Image.composite(centers, area, weight).convert("RGB")
    detail = color.filter(ImageFilter.UnsharpMask(radius=.8, percent=65, threshold=3))
    # Limit each channel to colors present under that pixel to prevent bright or dark halos.
    local = fine.convert("RGB")
    low = local.filter(ImageFilter.MinFilter(3)).resize(size, Image.Resampling.NEAREST)
    high = local.filter(ImageFilter.MaxFilter(3)).resize(size, Image.Resampling.NEAREST)
    small = ImageChops.lighter(low, ImageChops.darker(detail, high))
    small.putalpha(coverage.point(lambda a: round(max(0, min(255, 127.5 + 1.15 * (a - 127.5))))))
    return small


def monochrome(portrait, size, eyes=()):
    """Rasterize the silhouette and plumage independently on the target pixel grid."""
    sample = portrait.resize((size, size), Image.Resampling.LANCZOS)
    mask = sample.getchannel("A").point(lambda a: 255 if a >= 86 else 0)
    luminance = sample.convert("L")
    interior = mask.filter(ImageFilter.MinFilter(3))
    tones = [tone for tone, inside in zip(luminance.getdata(), interior.getdata()) if inside]
    if len(tones) < 4:
        tones = [tone for tone, inside in zip(luminance.getdata(), mask.getdata()) if inside]
    threshold = max(45, min(163, statistics.quantiles(tones, n=100, method="inclusive")[43]))
    local = luminance.filter(ImageFilter.GaussianBlur(size / 12))
    shape, light, blurred = mask.load(), luminance.load(), local.load()
    ink = Image.new("1", (size, size))
    pixels = ink.load()
    for y in range(size):
        for x in range(size):
            if not shape[x, y]:
                continue
            # Thin outlines keep a dark crown or bill visible on a black screen.
            rim = (x == 0 or y == 0 or x == size-1 or y == size-1 or
                   not (shape[x-1, y] and shape[x+1, y] and shape[x, y-1] and shape[x, y+1]))
            pixels[x, y] = rim or (light[x, y] > threshold and light[x, y] >= blurred[x, y] - 24)
    # A contrasting pixel at each reviewed eye position keeps the face legible.
    for x_percent, y_percent in eyes:
        x, y = int(x_percent * size / 100), int(y_percent * size / 100)
        if not (0 <= x < size and 0 <= y < size and shape[x, y]):
            raise ValueError(f"Eye outside the {size} px silhouette at {(x, y)}")
        neighbors = [bool(pixels[i, j])
                     for j in range(max(0, y-1), min(size, y+2))
                     for i in range(max(0, x-1), min(size, x+2))
                     if (i, j) != (x, y) and shape[i, j]]
        pixels[x, y] = sum(neighbors) < len(neighbors) / 2
    return ink


def prepare_species(code, bird, eyes):
    with Image.open(PACK / "web" / f"{code}-256.png") as portrait:
        if portrait.mode != "RGBA" or portrait.size != (256, 256) or portrait.getchannel("A").getextrema() != (0, 255):
            raise ValueError(f"{code}: expected a transparent 256 px color master")
        inline_color(portrait).save(PACK / "web" / f"{code}-32.png", optimize=True)
        for size in (16, 32):
            name = PACK / "oled" / f"{code}-{size}.png"
            if code not in DRAWN:
                glyph = monochrome(portrait, size, eyes)
                glyph.save(name, optimize=True)
                name.with_suffix(".bin").write_bytes(glyph.tobytes())
            with Image.open(name) as glyph:
                raw = name.with_suffix(".bin").read_bytes()
                if (glyph.mode != "1" or glyph.size != (size, size) or len(raw) != size * size // 8 or
                        Image.frombytes("1", glyph.size, raw).tobytes() != glyph.tobytes() or
                        not 0 < glyph.histogram()[255] < size * size):
                    raise ValueError(f"{code}: invalid {size} px display bitmap")
    with Image.open(bird["image"]) as photo:
        photo.thumbnail((160, 120), Image.Resampling.LANCZOS)
        photo.convert("RGB").save(PACK / "comparison/photos" / f"{code}.jpg", quality=86, optimize=True)


def gallery(birds):
    groups = defaultdict(list)
    for code, bird in birds.items():
        groups[bird["familyCommon"] or bird["family"]].append((code, bird))
    esc = html.escape
    sections = []
    for family, members in sorted(groups.items()):
        rows = []
        for code, bird in members:
            rows.append(f'''<tr><th scope="row">{esc(bird["commonName"])}<i>{esc(bird["scientificName"])}</i></th>
<td><a href="{esc(bird["photoURL"])}"><img class="photo" loading="lazy" src="photos/{code}.jpg" alt="Atlas reference"></a>
<small>{esc(bird["authorName"])} · <a href="{esc(bird["licenseURL"])}">{esc(bird["licenseName"])}</a></small></td>
<td><a href="../web/{code}-256.png"><img class="color" loading="lazy" src="../web/{code}-256.png" alt="Color emoji"></a></td>
<td><details class="pixels"><summary aria-label="Inspect the 32-pixel {esc(bird["commonName"])} color icon"><img loading="lazy" src="../web/{code}-32.png" width="32" height="32" alt=""></summary>
<img loading="lazy" src="../web/{code}-32.png" width="128" height="128" alt="4× pixel view"><a href="../web/{code}-32.png" download>Save PNG</a></details></td>
<td><a href="../oled/{code}-16.png"><img class="oled" loading="lazy" src="../oled/{code}-16.png" alt="16 by 16 OLED bitmap"></a></td>
<td><a href="../oled/{code}-32.png"><img class="oled" loading="lazy" src="../oled/{code}-32.png" alt="32 by 32 OLED bitmap"></a></td></tr>''')
        opened = " open" if members[0][1]["family"] == "Turdidae" else ""
        sections.append(f'''<details{opened}><summary>{esc(family)} <small>({len(rows)})</small></summary>
<div class="scroll"><table><thead><tr><th>Species</th><th>Atlas photo</th><th>Color portrait</th><th>32 px color</th><th>16 px OLED</th><th>32 px OLED</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></details>''')
    (PACK / "comparison/index.html").write_text(f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bird Atlas emoji by family</title>
<style>
*{{box-sizing:border-box}}body{{max-width:68rem;margin:2.5rem auto;padding:0 1rem;background:#f8f6ef;color:#243229;font:1rem/1.45 system-ui,sans-serif}}
h1{{font:normal clamp(2rem,6vw,3rem)/1.1 Georgia,serif}}details{{border-top:1px solid #c6cbbf}}summary{{padding:.7em 0;cursor:pointer;font-weight:600}}
.scroll{{overflow-x:auto}}table{{width:100%;min-width:42rem;border-collapse:collapse}}th,td{{padding:.6em .4em;text-align:center;border-bottom:1px solid #d9dbcf}}
th:first-child{{text-align:left}}tbody th{{font:normal 1.1rem Georgia,serif}}i,td small{{display:block}}i,small{{color:#516153;font-size:.8rem}}a{{color:#235e6a}}
.photo{{width:7rem;height:5.25rem;object-fit:contain}}.color{{width:4rem;height:4rem}}.oled{{width:4rem;height:4rem;background:#000;image-rendering:pixelated}}
.pixels{{border:0}}.pixels summary{{display:inline-block;padding:.3rem;cursor:zoom-in}}.pixels[open] summary{{cursor:zoom-out}}.pixels summary::-webkit-details-marker{{display:none}}.pixels img{{display:block;margin:auto;image-rendering:pixelated}}.pixels a{{display:block;font-size:.8rem}}
</style><main><h1>Bird Atlas emoji by family</h1><p>{len(birds)} species. Select a 32 px color icon to inspect its pixels at 4×.</p>
{"".join(sections)}</main></html>''', encoding="utf-8")


def package():
    destination = PROJECT / "output/bird-emoji.zip"
    destination.parent.mkdir(exist_ok=True)
    files = [PACK / "README.md", PACK / "preview.png", PACK / "credits.json"]
    for folder in ("web", "oled", "comparison", "examples"):
        files.extend(sorted(p for p in (PACK / folder).rglob("*") if p.is_file() and not p.name.startswith(".")))
    with TemporaryDirectory(dir=destination.parent) as tmp:
        archive = Path(tmp) / destination.name
        with ZipFile(archive, "w") as output:
            for file in files:
                compression = ZIP_STORED if file.suffix in {".png", ".jpg"} else ZIP_DEFLATED
                output.write(file, file.relative_to(PROJECT), compress_type=compression)
        with ZipFile(archive) as output:
            if len(output.namelist()) != len(files) or output.testzip() is not None:
                raise ValueError("Incomplete emoji archive")
        archive.replace(destination)


def main():
    birds = load_birds()
    missing = [code for code in birds if not (PACK / "web" / f"{code}-256.png").is_file()]
    if missing:
        raise ValueError(f"{len(missing)} color masters missing, starting with {missing[0]}")
    (PACK / "comparison/photos").mkdir(exist_ok=True)
    eyes = json.loads((PACK / "display-eyes.json").read_text(encoding="utf-8"))
    if set(eyes) != set(birds) - DRAWN:
        raise ValueError("Display eye positions do not cover the new portraits")
    for code, bird in birds.items():
        prepare_species(code, bird, eyes.get(code, []))
    gallery(birds)
    credits = {code: {"name": bird["commonName"], "photographer": bird["authorName"],
                      "source": bird["photoURL"], "license": bird["licenseName"], "licenseURL": bird["licenseURL"],
                      "usedAsArtReference": code not in {"norcar", "bkcchi"}} for code, bird in birds.items()}
    (PACK / "credits.json").write_text(json.dumps(credits, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    package()
    print(f"Verified and packaged color emoji, both OLED sizes, and reference photos for {len(birds)} species.")


if __name__ == "__main__":
    main()
