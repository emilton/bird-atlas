"""Display BirdNET-Go v2 identifications on an Adafruit #4567."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import time
from threading import Event, Thread
import warnings
import wave
from urllib.request import urlopen

from display import ROOT, Report, boot_animation, panel_buffer, phase_frame, screen_phase, startup
from screen_preview import FramePublisher, frame_path
from wifi import WifiStatus, watch_wifi


REFERENCE_BUILD = ROOT / "output/pi-zero-2w-first-run/live-3t/run.json"
ENGLISH_LABELS = Path("internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt")


def boot_frame(manifest, model):
    if manifest is None:
        return startup("unknown", False, model)
    data = json.loads(manifest.read_text())
    source = data.get("build", data)["source"]
    return startup(source["commit"], source["dirty"], model)


def species_index(labels):
    names = {}
    if labels.is_file():
        for line in labels.read_text().splitlines():
            scientific, sep, name = line.partition("_")
            if sep:
                names[scientific] = (name, "")
    for path in sorted((ROOT / "regional-packs").glob("*/species.json")):
        for species in json.loads(path.read_text())["species"]:
            for key in [species["scientificName"], *species["lookupNames"], *species["birdnetV24Names"]]:
                names[key] = (species["commonName"], species["code"])
    return names


def latest(db, names):
    # Open a short read-only transaction so the recorder can checkpoint its WAL.
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as con:
        row = con.execute("""
            SELECT d.id, l.scientific_name, d.detected_at, d.clip_name, d.begin_time
            FROM detections d JOIN labels l ON l.id = d.label_id
            JOIN label_types t ON t.id = l.label_type_id
            LEFT JOIN taxonomic_classes c ON c.id = l.taxonomic_class_id
            WHERE t.name = 'species' AND (c.name = 'Aves' OR c.id IS NULL)
            ORDER BY d.id DESC LIMIT 1
        """).fetchone()
    if row is None:
        return None
    row_id, scientific, stamp, clip, begin_ms = row
    name, code = names.get(scientific, (scientific, ""))
    offset = stamp - begin_ms / 1000 if begin_ms else None
    return Report(row_id, name, code, datetime.fromtimestamp(stamp).strftime("%H:%M"), clip or "", offset)


def call_tile(directory, clip, offset=None):
    if Path(clip).suffix.lower() != ".wav":
        return None
    try:
        path = (directory / clip).resolve()
        if path.is_relative_to(directory) and path.is_file():
            from spectrogram import from_wav
            return from_wav(path, offset)
    except ImportError:
        warnings.warn("Install NumPy to show detection spectrograms.", RuntimeWarning)
    except (OSError, EOFError, ValueError, wave.Error):
        # The recorder may publish the detection before its WAV is ready.
        pass
    return None


class CallPlot:
    """Only the current detection may publish a tile, even if its predecessor finishes late."""

    def __init__(self, worker, directory):
        self.worker = worker
        self.directory = directory
        self.key = None
        self.pending = None
        self.tile = None

    def update(self, report):
        key = (report.id, report.clip, report.call_offset) if report and report.clip else None
        if key != self.key:
            if self.pending is not None:
                self.pending.cancel()
            self.key, self.pending, self.tile = key, None, None
        if self.pending is not None and self.pending.done():
            self.tile = self.pending.result()
            self.pending = None
        if key and self.tile is None and self.pending is None:
            self.pending = self.worker.submit(call_tile, self.directory, report.clip, report.call_offset)
        return self.tile


class Panel:
    def __init__(self, screen, rotation):
        self.screen = screen
        self.rotation = rotation
        self.awake = True
        self.previous = None

    def present(self, frame):
        if frame is None:
            if self.awake:
                self.screen.poweroff()
                self.awake = False
            return
        bitmap = frame.tobytes()
        if bitmap != self.previous or not self.awake:
            self.screen.image(panel_buffer(frame, self.rotation))
            self.screen.show()
            if not self.awake:
                # Wake with fresh RAM content. The driver's poweron() also pulses RESET.
                self.screen.write_cmd(0xAF)
                self.awake = True
            self.previous = bitmap


def capture_running(card_file):
    """Read the actual PCM state without opening the microphone a second time."""
    if card_file is None:
        return True
    try:
        card = card_file.read_text().strip()
        if not card or not card.replace("_", "").isalnum():
            return False
        return any("state: RUNNING" in status.read_text()
                   for status in (Path("/proc/asound") / card / "pcm0c").glob("sub*/status"))
    except OSError:
        return False


def audio_receiving(url):
    """BirdNET watchdog samples from both local sound cards and FFmpeg streams."""
    try:
        with urlopen(url, timeout=1) as response:
            sources = json.load(response)["sources"]
        for source in sources:
            if source.get("state") == "HEALTHY" and source.get("last_dispatch"):
                stamp = datetime.fromisoformat(source["last_dispatch"].replace("Z", "+00:00"))
                if 0 <= time.time() - stamp.timestamp() < 15:
                    return True
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return False


@contextmanager
def watch_audio_levels(url):
    """Follow the recorder's read-only SSE meter without opening a second camera stream."""
    stop = Event()
    last_sample = float("-inf")

    def listen():
        nonlocal last_sample
        while not stop.is_set():
            try:
                with urlopen(url, timeout=12) as response:
                    for line in response:
                        if stop.is_set():
                            return
                        if line.startswith(b"data:"):
                            event = json.loads(line[5:])
                            if event.get("type") == "audio-level" and event.get("levels"):
                                last_sample = time.monotonic()
            except (OSError, ValueError, HTTPException, EOFError):
                pass
            stop.wait(1)

    worker = Thread(target=listen, name="recorder-levels", daemon=True)
    worker.start()
    try:
        yield lambda: time.monotonic() - last_sample < 15
    finally:
        stop.set()
        worker.join(timeout=1)


def run(present, args, names, current_wifi, is_capturing):
    # Baseline before the animation so an ID arriving during startup can surface afterwards.
    database_existed = args.database.is_file()
    try:
        existing = latest(args.database, names)
        last_id = existing.id if existing else 0
    except sqlite3.OperationalError:
        last_id = None if database_existed else 0

    cover = boot_frame(args.build, args.model_version)
    deadline = time.monotonic()
    for frame, milliseconds in boot_animation(cover):
        present(frame)
        deadline += milliseconds / 1000
        time.sleep(max(0, deadline - time.monotonic()))

    report = None
    appeared = None
    listening_since = None
    network_label = None
    network_since = deadline
    available = False
    directory = (args.clips or args.database.parent / "clips").resolve()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="oled-audio") as worker:
        plot = CallPlot(worker, directory)
        while True:
            now = time.monotonic()
            try:
                newest = latest(args.database, names)
                current_id = newest.id if newest else 0
                if last_id is not None and current_id > last_id:
                    report, appeared = newest, now
                elif report and newest and report.id == newest.id:
                    report = newest  # The clip path can arrive in a later poll.
                last_id = current_id
                available = True
            except sqlite3.OperationalError:
                available = False

            mode = "waiting"
            if is_capturing():
                if available and listening_since is None:
                    listening_since = now
                if listening_since is not None:
                    mode, _ = screen_phase(now, listening_since, appeared)
                    if mode == "listening" and not available:
                        mode = "waiting"
            else:
                listening_since = appeared = report = None
            tile = plot.update(report if mode == "bird" else None)
            wifi = WifiStatus()
            if mode == "listening":
                wifi = current_wifi()
                if wifi is not None and wifi.label != network_label:
                    network_label, network_since = wifi.label, now
            frame = phase_frame(mode, report, current_clock=datetime.now().strftime("%H:%M"),
                                phase=now - network_since, feature_age=None if appeared is None else now - appeared,
                                spectrum=tile, wifi=wifi)
            present(frame)
            # Start the interval after presentation. Slow polls and wakeups cannot bunch frames.
            time.sleep(1)


@contextmanager
def hardware_panel(rotation):
    import adafruit_ssd1305
    import board
    import busio
    import digitalio

    with busio.I2C(board.SCL, board.SDA) as i2c, digitalio.DigitalInOut(board.D4) as reset:
        screen = adafruit_ssd1305.SSD1305_I2C(128, 32, i2c, reset=reset)
        try:
            yield Panel(screen, rotation)
        finally:
            screen.poweroff()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="BirdNET-Go v2 observations.db")
    parser.add_argument("--build", type=Path, help="kit build.json or station run.json")
    parser.add_argument("--model-version", default="2.4", help="classifier version for the startup screen")
    parser.add_argument("--labels", type=Path, default=ROOT / "birdnet-go" / ENGLISH_LABELS)
    parser.add_argument("--clips", type=Path, help="WAV export directory (default: clips beside the database)")
    parser.add_argument("--capture-card-file", type=Path, default=os.getenv("BIRD_ATLAS_CAPTURE_CARD_FILE"),
                        help="show listening only while this ALSA card is actively capturing")
    parser.add_argument("--rotation", type=int, choices=(90, 270), default=90,
                        help="counterclockwise transform from portrait to panel memory")
    parser.add_argument("--driver", choices=("ssd1305", "virtual", "auto"),
                        default=os.getenv("BIRD_ATLAS_DISPLAY_DRIVER", "ssd1305"))
    parser.add_argument("--audio-health-url", default=os.getenv("BIRD_ATLAS_AUDIO_HEALTH_URL"),
                        help="BirdNET /api/v2/health/audio endpoint")
    parser.add_argument("--audio-level-url", help="BirdNET /api/v2/streams/audio-level SSE meter")
    args = parser.parse_args()
    if args.audio_level_url and args.audio_health_url:
        parser.error("Choose one recorder audio readiness endpoint.")
    driver = args.driver
    if driver == "auto":
        from panel_present import check
        try:
            present = check() == 0  # Allow the I²C bus to appear during boot.
        except FileNotFoundError:
            present = False
        driver = "ssd1305" if present else "virtual"
    hardware = hardware_panel(args.rotation) if driver == "ssd1305" else nullcontext(None)
    network = watch_wifi() if driver == "ssd1305" else nullcontext(lambda: None)
    publisher = FramePublisher(frame_path())
    names = species_index(args.labels)

    def capturing():
        if args.audio_health_url:
            return audio_receiving(args.audio_health_url)
        return capture_running(args.capture_card_file)

    capture = watch_audio_levels(args.audio_level_url) if args.audio_level_url else nullcontext(capturing)
    try:
        with hardware as panel, network as current_wifi, capture as is_capturing:
            def present(frame):
                if panel is not None:
                    panel.present(frame)
                publisher.present(frame)
            run(present, args, names, current_wifi, is_capturing)
    except KeyboardInterrupt:
        pass
    finally:
        publisher.path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
