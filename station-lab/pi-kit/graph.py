#!/usr/bin/env python3
"""Graph species detections offline, or plot station performance with Matplotlib."""
import argparse
import base64
import csv
import json
import math
import textwrap
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path


def write_activity(observations, atlas, caption, output):
    birds = json.loads((atlas / "articles.json").read_text(encoding="utf-8"))["species"]
    by_name = {alias.casefold(): code for code, bird in birds.items() for alias in bird["aliases"]}
    by_name.update({bird["scientificName"].casefold(): code for code, bird in birds.items()})
    counts = Counter()
    for row in observations:
        name = (row["scientific_name"] or "").strip()
        if not name:
            raise ValueError(f"Missing scientific_name at CSV line {observations.line_num}")
        counts[by_name.get(name.casefold(), name)] += 1
    names = {key: birds[key]["commonName"] if key in birds else key for key in counts}
    ranked = sorted(counts, key=lambda key: (-counts[key], names[key].casefold()))[:10]
    total, species = sum(counts.values()), len(counts)
    summary = f"{total} detection{'s' if total != 1 else ''} · {species} species"
    if species > len(ranked):
        summary += f" · Top {len(ranked)} shown"

    width, left, span = 800, 288, 431
    height = 143 + 54 * max(1, len(ranked))
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=str(width), height=str(height),
                      viewBox=f"0 0 {width} {height}", role="img",
                      attrib={"xmlns:xlink": "http://www.w3.org/1999/xlink", "aria-labelledby": "title description"})

    def element(tag, **attrs):
        return ET.SubElement(root, tag, {k: str(v) for k, v in attrs.items()})

    def label(x, y, value, size=16, fill="#263b33", **attrs):
        element("text", x=x, y=y, fill=fill, **{"font-family": "Helvetica, Arial, sans-serif",
                "font-size": size, **attrs}).text = value

    element("title", id="title").text = "Detections by species"
    element("desc", id="description").text = ". ".join(filter(None, [caption, summary] +
        [f"{names[key]}: {counts[key]}" for key in ranked]))
    element("rect", width=width, height=height, fill="#fffefa")
    label(26, 45, "Detections by species", 32, **{"font-family": "Georgia, serif"})
    label(27, 74, " · ".join(filter(None, (caption, summary))), 15, "#50655b")
    if ranked:
        maximum = counts[ranked[0]]
        magnitude = 10 ** math.floor(math.log10(maximum / 4))
        step = max(1, next(i * magnitude for i in (1, 2, 5, 10) if i * magnitude >= maximum / 4))
        step = math.ceil(step)
        limit = math.ceil(maximum / step) * step
        baseline = height - 41
        for tick in range(0, limit + 1, step):
            x = left + span * tick / limit
            element("line", x1=x, x2=x, y1=99, y2=baseline, stroke="#dce5dd")
            label(x, baseline + 21, str(tick), 14, "#50655b", **{"text-anchor": "middle"})
        for i, key in enumerate(ranked):
            y = 124 + i * 54
            lines = textwrap.wrap(names[key], width=26)
            for j, line in enumerate(lines):
                label(27, y + 6 + (j - (len(lines) - 1) / 2) * 19, line)
            length = span * counts[key] / limit
            element("rect", x=left, y=y-5, width=length, height=10, rx=4, fill="#71967f")
            if key in birds:
                # SVGs can be printed or rasterized well above the nominal screen size.
                path = atlas / birds[key]["emoji"]
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                element("image", x=left + length - 16, y=y - 16, width=32, height=32,
                        **{"xlink:href": "data:image/png;base64," + encoded})
            label(left+length+22, y+6, str(counts[key]), 16, **{"font-weight": "bold"})
    else:
        label(27, 132, "No detections in this file.")
    ET.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--atlas", type=Path, default=Path("bird-atlas"),
                    help="Extracted field guide directory containing articles.json (for observations.csv)")
    ap.add_argument("--caption", default="", help="Optional station or date shown on a species graph")
    args = ap.parse_args()
    with args.inputs[0].open(newline="", encoding="utf-8-sig") as handle:
        observations = csv.DictReader(handle)
        if "scientific_name" in (observations.fieldnames or ()):
            if len(args.inputs) != 1 or args.out.suffix.lower() != ".svg":
                ap.error("For a species graph, supply one observations CSV and an .svg output")
            try:
                write_activity(observations, args.atlas, args.caption, args.out)
            except (OSError, ValueError, KeyError) as exc:
                ap.error(str(exc))
            return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 1, figsize=(10, 7), layout="constrained")
    mode = None
    for src in args.inputs:
        with src.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        if not rows:
            ap.error(f"No samples in {src}")
        if "scientific_name" in rows[0]:
            ap.error("A species graph takes one observations CSV on its own")
        replay = "fixture" in rows[0]
        if mode is not None and mode != replay:
            ap.error("Supply replay summaries together or live host files together")
        mode = replay
        label = src.parent.name
        if replay:
            rows = [r for r in rows if r["inference_p95_ms"]]
            x = [r["fixture"] for r in rows]
            for ax, field in zip(axes, ["inference_p95_ms", "peak_rss_mib"]):
                ax.plot(x, [float(r[field]) for r in rows], "o-", label=label)
        else:
            for ax, field in zip(axes, ["daemon_rss_mib", "mem_available_mib"]):
                points = [(float(r["elapsed_s"]), float(r[field]) if r[field] else float("nan")) for r in rows]
                if any(r[field] for r in rows):
                    ax.plot(*zip(*points), label=label)
            if len(args.inputs) == 1:
                gaps = [float(r["elapsed_s"]) for r in rows if r.get("phase") == "maintenance"]
                resumed = [float(r["elapsed_s"]) for r in rows if r.get("phase") == "resumed"]
                if gaps and resumed:
                    for ax in axes:
                        ax.axvspan(gaps[0], resumed[0], color="gray", alpha=0.15, label="Scheduled maintenance")
    axes[0].set_ylabel("Inference p95 (ms)" if mode else "Daemon RSS (MiB)")
    axes[1].set_ylabel("Peak process RSS (MiB)" if mode else "Available system RAM (MiB)")
    axes[1].set_xlabel("Fixed audio fixture" if mode else "Elapsed seconds")
    fig.suptitle("BirdNET-Go fixed-fixture replay" if mode else "BirdNET-Go live station")
    for ax in axes:
        ax.grid(axis="y", alpha=.25)
        ax.set_ylim(bottom=0)
        if ax.lines:
            ax.legend(frameon=False)
    fig.savefig(args.out, dpi=150)


if __name__ == "__main__":
    main()
