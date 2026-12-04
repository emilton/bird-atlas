"""Create bounded, temporary listening copies without changing captured audio."""
from collections import OrderedDict
import json
import math
import re
import shutil
from pathlib import Path
import subprocess
import tempfile
import threading

RUMBLE_HZ = 100
NOISE_REDUCTION_DB = 6
TARGET_LUFS = -20
PEAK_DB = -2
MAX_GAIN_DB = 48
MAX_SECONDS = 120
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_CLIPS = 32
FILTERS = f"highpass=f={RUMBLE_HZ},afftdn=nr={NOISE_REDUCTION_DB}:nf=-40:tn=1"
PROCESS_LOCK = threading.Lock()
ENCODER_LOCK = threading.Lock()
PROCESSES = set()
DISABLED = threading.Event()


def set_enabled(enabled):
    """Stop an in-flight enhancement when the station enters embedded mode."""
    with PROCESS_LOCK:
        if enabled:
            DISABLED.clear()
        else:
            DISABLED.set()
            for process in list(PROCESSES):
                if process.poll() is None:
                    process.kill()


class PlaybackBusy(RuntimeError):
    pass


def run(arguments):
    """Keep errors private: encoder output can include source filesystem paths."""
    if not ENCODER_LOCK.acquire(timeout=2):
        raise PlaybackBusy("Recording processing is busy. Try again shortly.")
    try:
        with PROCESS_LOCK:
            if DISABLED.is_set():
                raise RuntimeError("Enhanced playback is disabled in embedded mode.")
            process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            PROCESSES.add(process)
        try:
            stdout, stderr = process.communicate(timeout=25)
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, arguments)
            return subprocess.CompletedProcess(arguments, process.returncode, stdout, stderr)
        except BaseException:
            if process.poll() is None:
                process.kill()
            process.communicate()
            raise
        finally:
            with PROCESS_LOCK:
                PROCESSES.discard(process)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("Enhanced playback could not be prepared.") from error
    finally:
        ENCODER_LOCK.release()


SPECTROGRAM_SIZE = (320, 112)
SPECTROGRAM_VERSION = 1


def render_spectrogram(source, destination, ffmpeg="ffmpeg"):
    """A small, monochrome picture of the whole clip, low to high at 0–8 kHz.

    Peak alignment only controls the picture's contrast. Audio is never changed.
    Limit decoding to the same two-minute bound as enhanced playback.
    """
    command = [ffmpeg, "-nostdin", "-hide_banner", "-threads", "1", "-filter_threads", "1",
               "-filter_complex_threads", "1", "-t", str(MAX_SECONDS), "-i", str(source)]
    measured = run([*command, "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"])
    match = re.search(r"max_volume: (-?[\d.]+) dB", measured.stderr)
    peak = float(match[1]) if match else 0
    width, height = SPECTROGRAM_SIZE
    filters = (f"aformat=channel_layouts=mono,aresample=16000,volume={-peak:.2f}dB,"
               f"showspectrumpic=s={width}x{height}:legend=0:color=channel:saturation=0:"
               "scale=log:fscale=lin:win_func=hann:stop=8000:drange=55:limit=-20,"
               "format=gray,negate")
    run([*command, "-lavfi", filters, "-frames:v", "1", "-c:v", "png", "-threads", "1",
         "-map_metadata", "-1", "-y", str(destination)])


def render(source, destination):
    """Denoise lightly, then apply one fixed, peak-safe loudness adjustment."""
    probe = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(source)])
    seconds = float(json.loads(probe.stdout)["format"]["duration"])
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
        raise RuntimeError("This recording is too long for enhanced playback.")
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-threads", "1", "-filter_threads", "1",
               "-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1"]
    analysis = run([*command, "-af", FILTERS + ",loudnorm=print_format=json", "-f", "null", "-"])
    # loudnorm reports its measurements as a final JSON object on stderr.
    values = json.loads(analysis.stderr[analysis.stderr.rfind("{"):analysis.stderr.rfind("}") + 1])
    loudness, peak = float(values["input_i"]), float(values["input_tp"])
    gain = 0
    if math.isfinite(loudness) and math.isfinite(peak) and loudness > -70:
        gain = min(TARGET_LUFS - loudness, PEAK_DB - peak, MAX_GAIN_DB)
    # Fixed gain avoids continually boosting the noisy, quiet tail of a clip.
    run([*command, "-af", FILTERS + f",volume={gain:.4f}dB", "-ar", "48000", "-c:a", "pcm_s16le",
         "-map_metadata", "-1", "-y", str(destination)])


class EnhancedCache:
    """Limit work to one encoder and keep only a small disposable WAV cache."""
    def __init__(self):
        self.directory = None
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def open(self, source):
        if DISABLED.is_set():
            raise RuntimeError("Enhanced playback is disabled in embedded mode.")
        # Backpressure rather than unbounded encoders on this public endpoint.
        if not self.lock.acquire(timeout=2):
            raise PlaybackBusy("Enhanced playback is busy. Try again shortly.")
        try:
            stat = source.stat()
            if stat.st_size > MAX_SOURCE_BYTES:
                raise RuntimeError("This recording is too large for enhanced playback.")
            key = (str(source.resolve()), stat.st_ino, stat.st_size, stat.st_mtime_ns)
            cached = self.entries.pop(key, None)
            if cached is None:
                if self.directory is None:
                    self.directory = tempfile.TemporaryDirectory(prefix="bird-atlas-playback-")
                with tempfile.NamedTemporaryFile(suffix=".wav", dir=self.directory.name, delete=False) as out:
                    cached = Path(out.name)
                try:
                    render(source, cached)
                    if cached.stat().st_size > MAX_CACHE_BYTES:
                        raise RuntimeError("Enhanced recording exceeds the playback cache limit.")
                except BaseException:
                    cached.unlink(missing_ok=True)
                    raise
            self.entries[key] = cached
            while len(self.entries) > MAX_CACHE_CLIPS or sum(p.stat().st_size for p in self.entries.values()) > MAX_CACHE_BYTES:
                _, old = self.entries.popitem(last=False)
                old.unlink(missing_ok=True)
            # Open while locked: an eviction cannot race the open. Open file
            # descriptors remain readable if a later request evicts this entry.
            return cached.open("rb")
        finally:
            self.lock.release()


CACHE = EnhancedCache()


class SpectrogramCache:
    """Disposable PNGs keyed by the original clip and the selected listening mode."""
    def __init__(self):
        self.directory = None
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def open(self, source, *, enhanced=False):
        if DISABLED.is_set():
            raise RuntimeError("Web spectrograms are disabled in embedded mode.")
        if not self.lock.acquire(timeout=2):
            raise PlaybackBusy("Spectrogram generation is busy. Try again shortly.")
        try:
            stat = source.stat()
            if stat.st_size > MAX_SOURCE_BYTES:
                raise RuntimeError("This recording is too large for a spectrogram.")
            key = (str(source.resolve()), stat.st_ino, stat.st_size, stat.st_mtime_ns, enhanced)
            cached = self.entries.pop(key, None)
            if cached is None:
                if self.directory is None:
                    self.directory = tempfile.TemporaryDirectory(prefix="bird-atlas-spectrum-")
                with tempfile.NamedTemporaryFile(suffix=".png", dir=self.directory.name, delete=False) as out:
                    cached = Path(out.name)
                try:
                    if enhanced:
                        # Pin a copy while rendering: WAV cache eviction cannot
                        # remove the file underneath FFmpeg. The original stays read-only.
                        with CACHE.open(source) as audio, tempfile.NamedTemporaryFile(suffix=".wav", dir=self.directory.name) as copy:
                            shutil.copyfileobj(audio, copy)
                            copy.flush()
                            render_spectrogram(Path(copy.name), cached)
                    else:
                        render_spectrogram(source, cached)
                    if cached.stat().st_size > 1024 * 1024:
                        raise RuntimeError("Spectrogram exceeds the image size limit.")
                except BaseException:
                    cached.unlink(missing_ok=True)
                    raise
            self.entries[key] = cached
            while len(self.entries) > 128 or sum(p.stat().st_size for p in self.entries.values()) > 4 * 1024 * 1024:
                _, old = self.entries.popitem(last=False)
                old.unlink(missing_ok=True)
            return cached.open("rb")
        finally:
            self.lock.release()


SPECTROGRAM_CACHE = SpectrogramCache()
