"""Regional checklist rarity by station-local calendar date for the offline atlas."""
from collections import defaultdict
from datetime import date


STATION_CHECKLIST = {"chicago": "chicago", "boston": "harbor"}


def rarity_catalog(seasons, birds):
    """Return a JSON-ready snapshot. A null cell has no comparable local rating."""
    regions = {}
    for station, key in STATION_CHECKLIST.items():
        area = seasons["regions"][key]
        regions[station] = {
            "label": area["label"], "scope": area["scope"], "sourceTitle": area["sourceTitle"],
            "sourceURL": area["sourceURL"], "seasons": area["seasons"], "levels": area["rarityScale"],
        }

    species = {}
    for code in birds:
        by_area = defaultdict(list)
        for row in seasons["species"].get(code, []):
            by_area[row["region"]].append(row)
        # A checklist can describe two older forms of a modern species, or just one
        # of those forms. Their frequencies do not establish the combined frequency.
        historical_parts = {row["sourceName"] for rows in by_area.values() if len(rows) > 1 for row in rows}
        station_values = {}
        for station, key in STATION_CHECKLIST.items():
            area = regions[station]
            rows = by_area[key]
            values = [None] * len(area["seasons"])
            if len(rows) == 1 and rows[0]["sourceName"] not in historical_parts:
                row = rows[0]
                if len(row["values"]) != len(values):
                    raise ValueError(f"{code}: incorrect number of seasonal ratings for {key}")
                for i, symbol in enumerate(row["values"]):
                    if symbol is None:
                        symbol = row.get("generalRarity")
                    elif symbol in ("-", "?"):
                        symbol = None
                    if symbol is not None and symbol not in area["levels"]:
                        raise ValueError(f"{code}: unrecognized {key} rarity code {symbol!r}")
                    values[i] = symbol
            station_values[station] = values
        species[code] = station_values
    return {"regions": regions, "species": species}


def season_index(region, local_date):
    """Index in the checklist's own printed order, including seasons spanning New Year."""
    day = date.fromisoformat(local_date) if isinstance(local_date, str) else local_date
    month_day = day.strftime("%m-%d")
    starts = [(season["start"], i) for i, season in enumerate(region["seasons"])]
    return max((entry for entry in starts if entry[0] <= month_day), default=max(starts))[1]


def rating_on(catalog, species_code, station, local_date):
    """Resolve a rating for one station and date. Higher ranks indicate scarcer birds."""
    region = catalog["regions"][station]
    index = season_index(region, local_date)
    values = catalog["species"].get(species_code, {}).get(station)
    if not values or values[index] is None:
        return None
    code = values[index]
    return {
        **region["levels"][code], "code": code, "region": region["label"],
        "season": region["seasons"][index]["label"], "sourceURL": region["sourceURL"],
    }
