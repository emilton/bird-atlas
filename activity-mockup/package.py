"""Build an offline reviewer copy with all linked atlas articles, photos and recordings."""
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from rarity_data import write_sample
from site_assets import MAST, activity_script, activity_styles, clip_page, clip_script, control_page, guide_navigation

SOURCE = Path(__file__).resolve().parent
OUT = SOURCE.parent / "output"
SITE = OUT / "bird-activity"
SITE.mkdir(exist_ok=True)
entry = (SOURCE / "index.html").read_text().replace("<body>", '<body data-atlas="atlas/" data-calls="atlas/species/audio/">')
for page in ("settings", "status"):
    entry = entry.replace(f'href="{page}.html"', f'href="atlas/{page}.html"')
css = activity_styles().removeprefix(MAST)
mast = MAST
entry = entry.replace('<link rel="stylesheet" href="../field-guide/assets/mast.css">', "<style>" + mast + "</style>")
entry = entry.replace('<link rel="stylesheet" href="activity.css">', "<style>" + css + "</style>")
entry = entry.replace('  <link rel="stylesheet" href="booper.css">\n', "")
# The local web server also serves the individual dashboard assets.
(SITE / "activity.css").write_text(mast + css)
with zipfile.ZipFile(OUT / "bird-atlas.zip") as atlas:
    species = json.loads(atlas.read("bird-atlas/articles.json"))["species"]
    credits = json.loads(atlas.read("bird-atlas/credits.json"))
    legacy_photos = {f"species/images/{code}.jpg" for code in species}
for name in legacy_photos:
    (SITE / "atlas" / name).unlink(missing_ok=True)
entry = entry.replace('  <script defer src="booper.js"></script>\n', "")
entry = entry.replace('  <script defer src="../field-guide/dist/preview-portraits.js"></script>\n', "")
sample = json.loads((SOURCE / "sample.js").read_text().removeprefix("const sample = ").rstrip(";\n"))
for code, bird in sample["species"].items():
    bird["photo"] = credits[code]["photo"]
write_sample(SOURCE / "sample.js", sample)
for name in ("sample.js", "activity.js"):
    script = (SOURCE / name).read_text().replace("../field-guide/dist/", "atlas/")
    if name == "activity.js":
        script = activity_script(species)
    (SITE / name).write_text(script)
    entry = entry.replace('  <script defer src="' + name + '"></script>\n', "")
    entry = entry.replace("</body>", "<script>\n" + script + "</script>\n</body>")
(SITE / "index.html").write_text(entry.replace("../field-guide/dist/", "atlas/"))
shutil.copytree(SOURCE / "assets", SITE / "assets", dirs_exist_ok=True)
# The atlas's distribution manifest already includes offline article navigation and media.
files = [SITE / name for name in ("index.html", "activity.css", "sample.js", "activity.js")]
clip_assets = {"activity.css": (SITE / "activity.css").read_bytes()}
for name in ("clip.js", "clip.css"):
    clip_assets[name] = clip_script().encode() if name == "clip.js" else (SOURCE / name).read_bytes()
    (SITE / name).write_bytes(clip_assets[name])
    files.append(SITE / name)
(SITE / "clip.html").write_text(clip_page(clip_assets, region="chicago"))
files.append(SITE / "clip.html")
files.extend(sorted((SITE / "assets").iterdir()))
(SITE / "atlas").mkdir(exist_ok=True)
for name in ("settings", "status"):
    page = control_page(name)
    dest = SITE / "atlas" / (name + ".html")
    dest.write_text(page)
    files.append(dest)
with zipfile.ZipFile(OUT / "bird-atlas.zip") as atlas:
    for info in atlas.infolist():
        relative = Path(info.filename).relative_to("bird-atlas")
        dest = SITE / "atlas" / relative
        if relative.as_posix() in legacy_photos:
            dest.unlink(missing_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if relative.suffix == ".html":
            page = atlas.read(info).decode("utf-8")
            region = "boston" if relative.name == "index-boston.html" else "chicago"
            page = guide_navigation(page, relative, region)
            dest.write_text(page, encoding="utf-8")
        else:
            with atlas.open(info) as source, dest.open("wb") as target:
                shutil.copyfileobj(source, target)
        files.append(dest)
for station in sample["register"].values():
    for bird in station.values():
        for call in bird["calls"]:
            dest = SITE / "atlas/species/audio" / call["clip"]
            shutil.copyfile(SOURCE / "calls" / call["clip"], dest)
            files.append(dest)
with tempfile.TemporaryDirectory(dir=OUT) as staging:
    completed = Path(staging) / "bird-activity-mockup.zip"
    with zipfile.ZipFile(completed, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as bundle:
        for path in files:
            bundle.write(path, str(Path("bird-activity") / path.relative_to(SITE)))
    completed.replace(OUT / completed.name)
print(f"Packaged {len(files)} files in {OUT / 'bird-activity-mockup.zip'}")
