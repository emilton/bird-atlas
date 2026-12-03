"""Rebuild the demo data and spectrograms from the atlas and matching decoded PCM WAVs."""
import argparse
import json
import random
import subprocess
import wave
from collections import defaultdict
from pathlib import Path

from rarity_data import write_sample

HERE = Path(__file__).resolve().parent
ATLAS = HERE.parent / "field-guide/dist"
COLORS = {"norcar": "#c55141", "bkcchi": "#67716e", "blujay": "#658db6",
          "amerob": "#b4794d", "amegfi": "#cca532", "moudov": "#ac9589",
          "rewbla": "#48494e", "houfin": "#b56470", "whbnut": "#8299a2", "dowwoo": "#545756"}
# One completed, illustrative spring day at each station. Columns follow COLORS.
CHICAGO = [
    [0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [0,0,0,1,0], [2,0,0,4,0], [6,4,1,9,0],
    [12,9,6,10,2], [16,12,9,6,4], [10,7,4,5,4], [8,6,3,2,4], [5,4,4,1,3], [3,2,2,1,3],
    [2,3,1,1,4], [3,2,1,1,3], [2,1,3,0,2], [3,2,2,1,4], [4,4,3,2,5], [6,3,2,5,2],
    [5,4,2,6,2], [4,2,0,5,0], [2,0,0,3,0], [0,0,0,1,0], [0,0,0,0,0], [0,0,0,0,0],
]
BOSTON = [
    [0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [0,0,0,2,0], [1,1,0,5,0], [3,6,2,8,1],
    [6,14,7,9,4], [7,12,8,6,3], [5,8,7,3,2], [4,7,5,2,3], [5,4,3,1,2], [2,4,2,0,1],
    [1,2,3,1,0], [2,4,1,0,2], [3,3,2,1,0], [1,4,3,2,2], [3,4,4,3,1], [4,5,2,5,3],
    [3,2,2,6,1], [2,1,1,3,0], [0,0,0,2,0], [0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0],
]

# Additional species, with one count per station-local hour.
CHICAGO_ADDITIONS = {
    "moudov": [0,0,0,0,2,4,5,4,4,2,1,1,1,1,1,2,2,3,3,2,1,0,0,0],
    "rewbla": [0,0,0,0,0,2,3,5,2,3,1,1,2,2,2,2,1,1,1,1,0,0,0,0],
    "houfin": [0,0,0,0,0,1,2,3,1,2,1,1,1,0,1,2,2,1,1,0,0,0,0,0],
    "whbnut": [0,0,0,0,0,0,1,2,2,1,0,1,1,0,0,1,1,0,1,0,0,0,0,0],
    "dowwoo": [0,0,0,0,0,1,1,1,0,1,0,0,1,0,1,0,0,1,0,0,0,0,0,0],
}
BOSTON_ADDITIONS = {
    "moudov": [0,0,0,0,1,2,4,3,2,1,2,1,1,1,0,1,2,3,2,2,0,0,0,0],
    "rewbla": [0,0,0,0,0,1,3,2,1,1,0,1,0,1,0,1,0,1,0,0,0,0,0,0],
    "whbnut": [0,0,0,0,0,2,4,3,2,2,1,1,2,1,1,1,1,2,1,0,0,0,0,0],
    "dowwoo": [0,0,0,0,0,1,2,2,0,1,0,1,0,0,1,0,1,0,0,0,0,0,0,0],
}


def demo_day(buckets, additions, seed):
    # Unique seconds per hour so table order and the selected pin are unambiguous.
    rng = random.Random(seed)
    rows = []
    for hour, counts in enumerate(buckets):
        codes = [code for code, count in zip(COLORS, counts) for _ in range(count)]
        for code, hourly_counts in additions.items():
            codes.extend([code] * hourly_counts[hour])
        times = rng.sample(range(3600), len(codes))
        rows.extend([hour * 3600 + t, code] for t, code in zip(times, codes))
    return sorted(rows, reverse=True)


def spectrogram(wav_path, dest, thumbnail):
    import numpy as np
    from PIL import Image

    size, hop, width = 1024, 256, 640
    window = np.hanning(size)
    with wave.open(str(wav_path)) as wav:
        assert wav.getsampwidth() == 2
        rate = wav.getframerate()
        frames = 1 + (max(0, wav.getnframes() - size) + hop - 1) // hop
        cols = min(width, frames)
        bins = min(size // 2 + 1, 1 + int(8000 * size / rate))
        peaks = np.zeros((cols, bins))
        # Pool 64 windows at a time. The FFT working set stays small even for long clips.
        for first in range(0, frames, 64):
            batch = min(64, frames - first)
            needed = (batch - 1) * hop + size
            wav.setpos(first * hop)
            raw = np.frombuffer(wav.readframes(needed), dtype="<i2")
            mono = raw.reshape(-1, wav.getnchannels()).mean(axis=1)
            if len(mono) < needed:
                mono = np.pad(mono, (0, needed - len(mono)))
            windows = np.lib.stride_tricks.sliding_window_view(mono, size)[::hop]
            magnitude = np.abs(np.fft.rfft(windows * window, axis=1)[:, :bins])
            column = np.arange(first, first + batch) * cols // frames
            starts = np.r_[0, np.flatnonzero(np.diff(column)) + 1]
            group = column[starts]
            peaks[group] = np.maximum(peaks[group], np.maximum.reduceat(magnitude, starts, axis=0))
    db = 20 * np.log10(np.maximum(peaks.T, 1))
    ceiling = np.percentile(db, 99.75)
    ink = np.clip((db - (ceiling - 49)) / 49, 0, 1) ** 1.45
    image = Image.fromarray(np.uint8(252 - 237 * ink[::-1]))
    image.resize((width, 160), Image.Resampling.BILINEAR).save(dest, optimize=True)
    image.resize((240, 60), Image.Resampling.LANCZOS).save(thumbnail, optimize=True)


def station_history(counts, additions, seed):
    history = {}
    for offset, date in enumerate(("2026-05-19", "2026-05-20")):
        rng = random.Random(seed + offset)
        rows = demo_day(counts, additions, seed + offset)
        # Earlier illustrative days have their own call times and activity levels.
        history[date] = [row for row in rows if rng.random() < (0.6 + 0.15 * offset)]
    return history


def scored_day(region, date, rows):
    scored = []
    for second, code in rows:
        rng = random.Random(f"{region}/{date}/{second}/{code}")
        scored.append([second, code, round(.70 + .299 * rng.random() ** 4, 5)])
    return scored


def species_register(region, days, species, ffmpeg):
    grouped = defaultdict(list)
    for date, rows in days.items():
        for second, code, score in rows:
            grouped[code].append((score, date, second))
    directory = HERE / "calls"
    directory.mkdir(exist_ok=True)
    register = {}
    for code, rows in grouped.items():
        times = [(date, second) for _, date, second in rows]
        by_date = defaultdict(list)
        for score, date, second in rows:
            by_date[date].append((second, score))
        daily = {date: {"count": len(sightings), "first": min(sightings)[0], "last": max(sightings)[0],
                        "maxConfidence": max(score for _, score in sightings)}
                 for date, sightings in sorted(by_date.items())}
        calls = []
        winners = sorted(rows, reverse=True)[:5]
        for index, (score, date, second) in enumerate(winners):
            filename = f"sample-{region}-{code}-{date}-{second}.mp3"
            duration = species[code]["audio"]["durationSeconds"]
            length = min(4, duration / 2)
            start = (duration - length) * (index + .5) / len(winners)
            subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-ss", str(start),
                            "-i", str(ATLAS / "species/audio" / (code + ".mp3")), "-t", str(length),
                            "-map_metadata", "-1", "-ac", "1", "-ar", "32000", "-b:a", "64k",
                            str(directory / filename)], check=True)
            calls.append({"at": [date, second], "confidence": score, "clip": filename})
        register[code] = {"count": len(rows), "first": min(times), "last": max(times),
                          "maxConfidence": winners[0][0], "calls": calls, "days": daily}
    return register


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav_dir", type=Path, help="16-bit PCM WAV files named by atlas code")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg for the sample call excerpts")
    args = parser.parse_args()
    articles = json.loads((ATLAS / "articles.json").read_text())["species"]
    credits = json.loads((ATLAS / "credits.json").read_text())
    species = {}
    for code, color in COLORS.items():
        species[code] = {"name": articles[code]["commonName"], "latin": articles[code]["scientificName"],
                         "massGrams": articles[code]["traits"]["massGrams"],
                         "color": color, "photo": credits[code]["photo"],
                         "audio": {k: credits[code]["audio"][k] for k in (
                             "type", "recorder", "durationSeconds", "license", "sourceURL", "licenseURL")}}
        spectrogram(args.wav_dir / (code + ".wav"), HERE / "assets" / (code + "-sound.png"),
                    HERE / "assets" / (code + "-sound-small.png"))
    today = "2026-05-21"
    sample = {"date": today, "species": species, "stations": {}, "register": {}}
    for region, counts, additions, seed in (("chicago", CHICAGO, CHICAGO_ADDITIONS, 41),
                                             ("boston", BOSTON, BOSTON_ADDITIONS, 42)):
        day = demo_day(counts, additions, seed)
        history = station_history(counts, additions, 141 if region == "chicago" else 241)
        days = {date: scored_day(region, date, rows) for date, rows in {**history, today: day}.items()}
        sample["stations"][region] = days[today]
        sample["register"][region] = species_register(region, days, species, args.ffmpeg)
    write_sample(HERE / "sample.js", sample)


if __name__ == "__main__":
    main()
