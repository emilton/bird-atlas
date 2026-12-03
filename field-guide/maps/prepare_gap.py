"""Extract the USGS CONUS_2001 range classes on the atlas Albers grid.

Usage: python prepare_gap.py INPUT_DIR
Inputs: HUCs_lower48.gdb, birds.txt (National_GAP_Birds_Range_Table.txt).
Writes gap-layers.npz keyed by USGS species code. Dependencies: fiona, rasterio, numpy.
"""
from pathlib import Path
import sys

import fiona
import numpy as np
from rasterio.features import rasterize
from rasterio.transform import from_origin

WIDTH, HEIGHT = 900, 560
WEST, NORTH, STEP = -2560000, 3320000, 5600
GRID = from_origin(WEST, NORTH, STEP, STEP)
# intGapSeas 1–8 from the collection FGDC metadata, in source order.
SEASON = {1: 1, 2: 4, 3: 3, 4: 2, 5: 4, 6: 6, 7: 6, 8: 5}


def watershed_grid(folder):
    grid = np.zeros((HEIGHT, WIDTH), dtype=np.int32)
    ids = {}
    with fiona.open(folder / "HUCs_lower48.gdb", layer="Hucs") as features:
        if features.crs.to_epsg() != 5070:
            raise ValueError("Expected NAD83 / Conus Albers (EPSG:5070)")
        group = []
        for feature in features:
            key = feature.properties["HUC12RNG"]
            if key not in ids:
                ids[key] = len(ids) + 1
            group.append((feature.geometry.__geo_interface__, ids[key]))
            if len(group) == 256:
                rasterize(group, out=grid, transform=GRID)
                group.clear()
        if group:
            rasterize(group, out=grid, transform=GRID)
    return grid, ids


def prepare(folder):
    grid, ids = watershed_grid(folder)
    # The range table contains a single row per species and modified HUC.
    # Use the original watershed IDs as strings to preserve leading zeroes.
    layers = {}
    with (folder / "birds.txt").open() as source:
        if source.readline().strip() != "strUC,strHUC12RNG,intGapOrigin,intGapPres,intGapRepro,intGapSeas":
            raise ValueError("Unexpected USGS range table")
        for line in source:
            code, watershed, origin, presence, _, season = line.rstrip().split(",")
            if presence not in ("1", "6"):
                continue
            code = code.strip('"')
            watershed = watershed.strip('"')
            if code not in layers:
                layers[code] = np.zeros(len(ids) + 1, dtype="uint8")
            value = 5 if origin == "6" else SEASON[int(season)]
            index = ids[watershed]
            previous = layers[code][index]
            if previous and previous != value:
                raise ValueError(f"Conflicting USGS seasons for {code} in {watershed}")
            layers[code][index] = value
    np.savez_compressed(folder / "gap-layers.npz", **{code: values[grid] for code, values in layers.items()})
    print(f"Prepared {len(layers)} USGS range layers from {len(ids)} watersheds.")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
