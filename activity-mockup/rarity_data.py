"""Attach the two regional checklist ratings for the dashboard's observation date."""
import json
from pathlib import Path
import sys

GUIDE = Path(__file__).resolve().parents[1] / "field-guide"
sys.path.insert(0, str(GUIDE))
from rarity import rarity_catalog, rating_on


def seasonal_catalog(species):
    """Share the atlas's checked rarity scale with live and offline dashboards."""
    seasons = json.loads((GUIDE / "data/seasons.json").read_text())
    return rarity_catalog(seasons, species)


def add_ratings(sample):
    catalog = seasonal_catalog(sample["species"])
    sample["rarity"] = {}
    for station, rows in sample["stations"].items():
        region = catalog["regions"][station]
        ratings = {}
        for code in sorted({row[1] for row in rows}):
            rating = rating_on(catalog, code, station, sample["date"])
            if rating:
                ratings[code] = {key: rating[key] for key in ("rank", "label", "season", "basis")}
        sample["rarity"][station] = {"region": region["label"], "ratings": ratings}
    return sample


def write_sample(path, sample):
    payload = "const sample = " + json.dumps(add_ratings(sample), ensure_ascii=False, separators=(",", ":")) + ";\n"
    if not path.exists() or path.read_text() != payload:
        path.write_text(payload)
