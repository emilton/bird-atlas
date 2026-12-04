"""Read microphone histories without a combined database or a background index."""
from contextlib import closing
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import os

from inputs import BASE, PRIMARY
import matches
from station_activity import day_param, midnight, read_activity, stamp


def root_for(ident):
    return Path("/data") if ident == PRIMARY else BASE / ident / "data"


def report(ident, view, params, now, store=None):
    root = root_for(ident)
    result = read_activity(view, params, root / "observations.db", root / "clips", now.tzinfo, now, matches=(store, ident) if store else None)
    if ident == PRIMARY:
        return result
    for row in result.get("rows", []):
        row[3] = ident + "/" + str(row[3])
    for call in result.get("calls", []):
        call["id"] = ident + "/" + str(call["id"])
    return result


def combined(view, reports):
    first, *others = reports
    if not others:
        return first
    result = dict(first)
    result["species"] = {k: v for r in reports for k, v in r["species"].items()}
    result["state"] = "ready" if any(r["state"] == "ready" for r in reports) else "waiting"
    if view == "day":
        result["rows"] = sorted((row for r in reports for row in r["rows"]), key=lambda row: row[0], reverse=True)
    elif view == "calls":
        result["calls"] = sorted((c for r in reports for c in r["calls"]),
                                 key=lambda c: (c["confidence"] or 0, c["at"]), reverse=True)[:5]
    else:
        result["total"] = sum(r["total"] for r in reports)
        result["first"] = min((r["first"] for r in reports if r["first"]), default=None)
        result["last"] = max((r["last"] for r in reports if r["last"]), default=None)
        species = {}
        for r in reports:
            for bird, entry in r["entries"]:
                if bird not in species:
                    species[bird] = dict(entry)
                    continue
                total = species[bird]
                for key in ("count", "recorded"):
                    total[key] += entry[key]
                total["first"] = min(total["first"], entry["first"])
                total["last"] = max(total["last"], entry["last"])
                scores = (total["maxConfidence"], entry["maxConfidence"])
                total["maxConfidence"] = max((v for v in scores if v is not None), default=None)
        result["entries"] = list(species.items())
    return result


def query(ids, view, params):
    ids = list(ids)
    now = datetime.now(ZoneInfo(os.getenv("TZ", "America/Chicago")))
    if len(ids) == 1:
        result = report(ids[0], view, params, now)
        if view == "register":
            result["microphones"] = {ids[0]: [sum(s["count"] for _, s in result["entries"]), len(result["entries"])]}
        return result
    store = matches.store_path()
    reports = {ident: report(ident, view, params, now, store) for ident in ids}
    result = combined(view, list(reports.values()))
    if view == "calls":
        return result
    # Restore the individual microphones' original counts for the comparison table.
    # This reads only saved duplicate rows. No time-window matching runs in a read query.
    raw = {ident: {name: stats["count"] for name, stats in data.get("entries", [])}
           for ident, data in reports.items()}
    if store:
        # Match metadata can outlive a configured input. Restrict summaries to
        # the requested microphones, including after removing an old input.
        where, args = " WHERE winner=0 AND station IN (" + ",".join("?" for _ in ids) + ")", list(ids)
        if view == "day":
            start = end = day_param(result["date"])
        else:
            start = day_param(params["from"]) if "from" in params else None
            end = day_param(params["to"]) if "to" in params else None
        if start:
            where += " AND epoch>=?"
            args.append(midnight(start, now.tzinfo))
        if end and end < date.max:
            where += " AND epoch<?"
            args.append(midnight(end + timedelta(days=1), now.tzinfo))
        with closing(matches.connect(store, "ro")) as con:
            if view == "day":
                result["alsoHeard"] = [[station, species, stamp(t, now.tzinfo)[1]] for station, species, t in
                                       con.execute("SELECT station,species,epoch FROM atlas_match_members"+where, args)]
            else:
                for station, species, count in con.execute("SELECT station,species,count(*) FROM atlas_match_members" +
                                                          where + " GROUP BY station,species", args):
                    counts = raw[station]
                    counts[species] = counts.get(species, 0) + count
    if view == "register":
        result["microphones"] = {ident: [sum(counts.values()), len(counts)] for ident, counts in raw.items()}
    return result
