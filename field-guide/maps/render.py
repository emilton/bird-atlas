"""Render all lower-48 maps from the range manifest and prepared source layers.

Run on the build computer. The published atlas serves only the resulting static files.
"""
import argparse
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
from rasterio.features import rasterize
from shapely.geometry import box, shape
from shapely.ops import transform, unary_union

from prepare_gap import GRID, HEIGHT, STEP, WEST, WIDTH, NORTH

HERE = Path(__file__).resolve().parent
CLASSES = {
    1: ("Year-round", "#548778"), 2: ("Summer", "#D89B50"),
    3: ("Winter", "#6096BE"), 4: ("Migration", "#A088B5"),
    5: ("Occasional visitor", "#B96177"), 6: ("Season unspecified", "#85945E"),
    7: ("Recorded occurrence", "#316B83"),
}
# When combining historical taxa, regular use takes precedence over marginal records.
PRIORITY = (0, 6, 5, 4, 2, 3, 1)
PROJECT = Transformer.from_crs(4326, 5070, always_xy=True).transform


def raster(geometries):
    values = [(g, 1) for g in geometries if not g.is_empty]
    return rasterize(values, out_shape=(HEIGHT, WIDTH), transform=GRID, dtype="uint8").astype(bool)


def selected_geometry(folder, name, predicate):
    region = box(-134, 20, -57, 55)
    data = json.loads((folder / (name + ".json")).read_text())
    for feature in data["features"]:
        if predicate(feature["properties"]):
            piece = shape(feature["geometry"]).intersection(region)
            if not piece.is_empty:
                yield transform(PROJECT, piece)


def basemap(folder):
    usa = lambda attributes: attributes["ADM0_A3"] == "USA"
    land = unary_union(list(selected_geometry(folder, "land", usa)))
    territory = unary_union(list(selected_geometry(folder, "countries", usa)))
    other = unary_union(list(selected_geometry(folder, "land", lambda a: not usa(a))))
    foreign = unary_union(list(selected_geometry(folder, "countries", lambda a: not usa(a))))
    waters = unary_union(list(selected_geometry(folder, "usa-waters", lambda a: a["mrgid"] == 8456)))
    if waters.is_empty:
        raise ValueError("Missing continental U.S. maritime boundary")
    coast = territory.buffer(150000).intersection(waters).difference(foreign)
    domain = raster([territory, coast])
    us_land = raster([land])
    background = np.full((HEIGHT, WIDTH, 3), (220, 234, 238), dtype="uint8")
    background[raster([other])] = (229, 231, 222)
    background[us_land] = (247, 244, 231)
    states = list(selected_geometry(folder, "states", usa))
    borders = raster([land.boundary, *states])
    return background, borders, domain, us_land, raster([territory]) & ~us_land


def merge_layers(layers):
    result = np.zeros((HEIGHT, WIDTH), dtype="uint8")
    for category in PRIORITY[1:]:
        for layer in layers:
            result[layer == category] = category
    if len(layers) > 1:
        summer = np.logical_or.reduce([a == 2 for a in layers])
        winter = np.logical_or.reduce([a == 3 for a in layers])
        result[summer & winter] = 1
    return result


def compose(layer, base, land_only=False):
    background, borders, domain, us_land, lakes = base
    image = background.copy()
    values = layer.copy()
    values[~(us_land if land_only else domain)] = 0
    for category, (_, color) in CLASSES.items():
        image[values == category] = tuple(bytes.fromhex(color[1:]))
    # Tint mapped water so lake and coast outlines survive broad watershed fills.
    water = ~us_land & (values > 0) & (values != 7)
    image[water] = image[water] * .75 + background[water] * .25
    freshwater = water & lakes
    image[freshwater] = image[freshwater] * .4 + background[freshwater] * .6
    image[borders] = image[borders] * .65 + np.array([63, 78, 75]) * .35
    interior = borders & (values > 0)
    image[interior] = image[interior] * .55 + np.array([249, 246, 228]) * .45
    result = Image.fromarray(image)
    draw = ImageDraw.Draw(result)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 15)
    except OSError:
        font = ImageFont.load_default(size=15)
    for city, lon, lat in (("Chicago", -87.63, 41.88), ("Boston", -71.06, 42.36)):
        easting, northing = PROJECT(lon, lat)
        x, y = (easting - WEST) / STEP, (NORTH - northing) / STEP
        nearby = values[int(y)-5:int(y)+6, int(x)-5:int(x)+6]
        if not np.any(nearby == 7):
            draw.ellipse((x-3.5, y-3.5, x+3.5, y+3.5), fill="#263B38", outline="white", width=1)
        draw.text((x+6, y-7), city, font=font, anchor="lm", fill="#233733",
                  stroke_width=2, stroke_fill="#fbfbf5")
    return result, sorted(int(x) for x in np.unique(values) if x)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--manifest", type=Path, default=HERE.parent / "data/ranges.json")
    parser.add_argument("--supplements", type=Path, default=HERE / "supplemental-layers.zip")
    parser.add_argument("--output", type=Path, default=HERE.parent / "media/ranges")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    base = basemap(args.inputs)
    catalog = json.loads(args.manifest.read_text())
    with np.load(args.inputs / "gap-layers.npz") as gap, ZipFile(args.supplements) as supplement:
        for code, record in catalog.items():
            codes = record.get("gapCodes", [])
            if codes:
                layer = merge_layers([gap[key] for key in codes])
            else:
                with Image.open(BytesIO(supplement.read(code + ".png"))) as src:
                    layer = np.array(src)
            if layer.shape != (HEIGHT, WIDTH) or not np.isin(layer, [0, *CLASSES]).all():
                raise ValueError(f"Invalid map layer for {code}")
            result, classes = compose(layer, base, land_only=record.get("surface") == "land")
            if not classes:
                raise ValueError(f"No geographic evidence visible for {code}")
            record["legend"] = [dict(label=CLASSES[i][0], color=CLASSES[i][1]) for i in classes]
            result.save(args.output / (code + ".jpg"), quality=91, optimize=True, subsampling=0)
    args.manifest.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n")
    print(f"Rendered {len(catalog)} lower-48 species maps.")


if __name__ == "__main__":
    main()
