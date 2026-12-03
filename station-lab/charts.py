"""Make a benchmark figure and CSV tables from saved station-lab results."""
import argparse
import json
from pathlib import Path
import statistics
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from records import metric_rows, write_csvs

PANELS = [
    ("inference_p95_ms", "Inference per window", "p95 · ms"),
    ("recent_during_replay_p95_ms", "Latest 20 detections", "p95 · ms"),
    ("seek_during_replay_p95_ms", "4 KiB audio seek", "p95 · ms"),
    ("peak_process_rss_mib", "Peak process memory", "MiB"),
    ("classifier_load_ms", "Classifier startup", "ms"),
    ("hits", "Above-threshold windows", "count"),
]
COLORS = ["#006d70", "#ae541c", "#6750a0", "#335597", "#964060", "#506e3c"]


def load_series(groups):
    entries, seen, names = [], set(), set()
    host_fixture = None
    for group in groups:
        if len(group) < 2:
            raise ValueError("Each --series needs a label and at least one result file or directory")
        label, *inputs = group
        if label in names:
            raise ValueError(f"Use one --series argument per label: {label}")
        names.add(label)
        signature = None
        count = 0
        for item in inputs:
            path = Path(item)
            paths = sorted(path.rglob("result.json")) if path.is_dir() else [path]
            if not paths:
                raise ValueError(f"No result.json files under {item}")
            for source in paths:
                result = json.loads(source.read_text())
                if result.get("format") != 2:
                    raise ValueError(f"{source} predates raw timing exports. Run this version of the lab")
                run_id = result["run_id"]
                if run_id in seen:
                    raise ValueError(f"Run included twice: {run_id}")
                seen.add(run_id)
                pair = (result["host"], result["files_sha256"]["recording"])
                if host_fixture is not None and pair != host_fixture:
                    raise ValueError("Use separate figures for different hosts, OS releases or recordings")
                host_fixture = pair
                config = [result[k] for k in ("source", "go", "onnxruntime", "build_tags", "files_sha256",
                                              "inference_threads", "threshold", "window_s", "lab_sha256")]
                if signature is not None and signature != config:
                    raise ValueError(f"Series '{label}' mixes different configurations. Use separate labels")
                signature = config
                entries.append((label, result))
                count += 1
        if count == 0:
            raise ValueError(f"No runs in {label}")
    return entries


def render(directory, runs):
    names = list(dict.fromkeys(label for label, _ in runs))
    rows = [row for series, result in runs for row in metric_rows(series, result)]
    overlaps = sorted({row["overlap_s"] for row in rows}, reverse=True)
    counts = [sum(series == name for series, _ in runs) for name in names]
    ink, dim = "#192d36", "#455b64"
    fig, axes = plt.subplots(2, 3, figsize=(12.0, 7.55))
    fig.subplots_adjust(left=.072, right=.976, bottom=.13, top=.74, hspace=.65, wspace=.36)
    first = rows[0]
    fig.text(.055, .945, "BirdNET-Go station benchmark", fontsize=24, weight="bold", color=ink)
    fig.text(.057, .896, f"{first['cpu']}  /  {first['platform']}  /  {first['recording_s']:g}-second audio replay",
             fontsize=11, color=dim)
    handles = [Line2D([], [], color=COLORS[i % len(COLORS)], marker="o", markersize=6, linewidth=2,
                      label=f"{label}  ({counts[i]} runs)") for i, label in enumerate(names)]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(.05, .867), frameon=False,
               ncol=min(4, len(handles)), fontsize=10, handlelength=1.6)
    spacing = .52 / len(names)
    for ax, (key, title, unit) in zip(axes.flat, PANELS):
        ax.set_title(title, loc="left", fontsize=12, weight="bold", color=ink, pad=12)
        ax.set_ylabel(unit, fontsize=9, color=dim)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dfe6e7", linewidth=.8)
        maximum = max(row[key] for row in rows)
        ax.set_ylim(0, max(1, maximum * 1.16) if key == "hits" else (maximum * 1.16 or 1))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=key == "hits", min_n_ticks=3))
        if key == "hits" and maximum <= 8:
            ax.set_yticks(range(int(maximum) + 1))
        for tick, overlap in enumerate(overlaps):
            for i, name in enumerate(names):
                values = [row[key] for row in rows if row["series"] == name and row["overlap_s"] == overlap]
                if not values:
                    continue
                x = tick + (i - (len(names) - 1) / 2) * spacing
                width = min(.115, spacing * .64)
                jittered = [x + width * (j / max(len(values) - 1, 1) - .5) if len(values) > 1 else x
                            for j in range(len(values))]
                color = COLORS[i % len(COLORS)]
                ax.scatter(jittered, values, color=color, edgecolors="white", linewidths=.55, s=31, zorder=3)
                ax.plot([x - width * .64, x + width * .64], [statistics.median(values)] * 2,
                        color=color, linewidth=2.4, solid_capstyle="round", zorder=4)
        ax.set_xlim(-.5, len(overlaps) - .5)
        ax.set_xticks(range(len(overlaps)), [f"{v:g} s overlap" for v in overlaps])
        ax.tick_params(axis="both", labelsize=9, length=0, pad=5, colors=dim)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c7d2d5")
    fig.text(.055, .05, "Each dot is one replay. The line marks the median across repeats. "
             "List and seek times cover the in-process API handler.", color=dim, fontsize=9)
    for ext in ("png", "svg"):
        fig.savefig(directory / f"benchmark.{ext}", dpi=155, facecolor="white")
    plt.close(fig)


def render_timeline(directory, runs):
    names = list(dict.fromkeys(label for label, _ in runs))
    overlaps = sorted({p["overlap_s"] for _, result in runs for p in result["replays"]}, reverse=True)
    fig, axs = plt.subplots(len(overlaps), 1, squeeze=False, sharex=True,
                            figsize=(12.0, 2.4 * len(overlaps) + 2.3))
    fig.subplots_adjust(left=.077, right=.975, top=.76, bottom=.17, hspace=.32)
    first = runs[0][1]
    fig.text(.055, .94, "Inference across the recording", fontsize=23, weight="bold", color="#192d36")
    fig.text(.057, .88, first["host"]["cpu"] + "  /  median per window across repeat runs", fontsize=11, color="#455b64")
    handles = [Line2D([], [], color=COLORS[i % len(COLORS)], linewidth=2, label=name)
               for i, name in enumerate(names)]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(.05, .855), frameon=False, ncol=len(names))
    for ax, overlap in zip(axs[:, 0], overlaps):
        for i, name in enumerate(names):
            windows = {}
            hits = set()
            for series, result in runs:
                if series != name:
                    continue
                for replay in result["replays"]:
                    if replay["overlap_s"] != overlap:
                        continue
                    step = replay["step_samples"] / replay["sample_rate_hz"]
                    hits.update(h["start_s"] for h in replay["hits"])
                    for j, ms in enumerate(replay["samples_ms"]["inference"]):
                        windows.setdefault(round(step * j, 6), []).append(ms)
            if not windows:
                continue
            color = COLORS[i % len(COLORS)]
            xs = sorted(windows)
            medians = [statistics.median(windows[x]) for x in xs]
            ax.fill_between(xs, [min(windows[x]) for x in xs], [max(windows[x]) for x in xs],
                            color=color, alpha=.10, linewidth=0)
            ax.plot(xs, medians, color=color, linewidth=1.5)
            hit_starts = {round(h, 6) for h in hits}
            positive = [k for k, x in enumerate(xs) if x in hit_starts]
            ax.scatter([xs[k] for k in positive], [medians[k] for k in positive], color=color,
                       marker="^", edgecolors="white", linewidths=.5, s=43, zorder=3)
        ax.set_title(f"{overlap:g} s overlap", loc="left", fontsize=12, weight="bold", color="#192d36", pad=6)
        ax.set_ylabel("Inference · ms", fontsize=9, color="#455b64")
        ax.set_ylim(bottom=0)
        ax.margins(x=.01)
        ax.grid(axis="y", color="#dfe6e7", linewidth=.8)
        ax.tick_params(length=0, colors="#455b64", labelsize=9)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=4))
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c7d2d5")
    axs[-1, 0].set_xlabel("Start of audio window · seconds", fontsize=10)
    fig.text(.055, .045, "Shading spans the observed runs. Triangles mark windows with an above-threshold hit in at least one run.",
             fontsize=9, color="#455b64")
    fig.savefig(directory / "timeline.png", dpi=155, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--series", nargs="+", action="append", required=True, metavar="LABEL-OR-PATH")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    runs = load_series(args.series)
    args.out.mkdir(parents=True, exist_ok=True)
    write_csvs(args.out, runs)
    render(args.out, runs)
    render_timeline(args.out, runs)
    print(f"Saved {len(runs)} runs in {args.out.resolve()} (metrics.csv, samples.csv, benchmark.png, benchmark.svg, timeline.png)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(str(exc))
