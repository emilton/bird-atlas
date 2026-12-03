"""One-bit call thumbnails for the 32 × 32 OLED tile."""
import wave

import numpy as np
from PIL import Image


SECONDS = 2
SIDE = 32
MAX_HZ = 8000


def from_pcm(samples, rate):
    """Map up to two seconds of normalized mono samples to fixed time/frequency bins."""
    count = SECONDS * rate
    size = max(32, round(0.032 * rate))
    sample = np.zeros(count + size, dtype=np.float32)
    used = min(len(samples), count)
    sample[size // 2:size // 2 + used] = samples[:used]
    # Four overlapping Hann windows per pixel column preserve brief calls.
    centers = ((np.arange(SIDE * 4) + 0.5) * count / (SIDE * 4)).astype(int)
    windows = np.lib.stride_tricks.sliding_window_view(sample, size)
    taper = np.hanning(size).astype(np.float32)
    gain = 2 / taper.sum()
    temporal_peaks = np.empty((SIDE, size // 2 + 1), dtype=np.float32)
    # Process four columns at a time to bound temporary FFT buffers on the Zero.
    for col in range(0, SIDE, 4):
        block = windows[centers[4 * col:4 * (col + 4)]]
        block -= block.mean(axis=1, keepdims=True)
        block *= taper
        magnitude = np.abs(np.fft.rfft(block, axis=1)) * gain
        temporal_peaks[col:col + 4] = magnitude.reshape(4, 4, -1).max(axis=1)

    frequencies = np.fft.rfftfreq(size, 1 / rate)
    band_edges = np.searchsorted(frequencies, np.linspace(0, MAX_HZ, SIDE + 1))
    bands = np.zeros((SIDE, SIDE))
    for band, (lo, hi) in enumerate(zip(band_edges, band_edges[1:])):
        if hi > lo:
            bands[SIDE - 1 - band] = temporal_peaks[:, lo:hi].max(axis=1)
    db = 20 * np.log10(np.maximum(bands, 1e-8))
    # One white pixel marks a prominent component. A fixed floor keeps silence dark.
    cutoff = max(-72, db.max() - 22, np.median(db) + 10)
    return Image.fromarray(db > cutoff)


def read_window(wav, start, count):
    wav.setpos(start)
    raw = wav.readframes(count)
    channels = wav.getnchannels()
    if not count or len(raw) != count * channels * 2:
        raise EOFError("The recording is still being written")
    return np.frombuffer(raw, dtype="<i2").reshape(-1, channels).mean(axis=1, dtype=np.float32)


def from_wav(path, call_offset=None):
    """Read two seconds around the reported call, or the midpoint for an undated clip."""
    with wave.open(str(path)) as wav:
        if wav.getsampwidth() != 2 or wav.getcomptype() != "NONE":
            raise ValueError("The station spectrogram expects 16-bit PCM WAV audio")
        rate = wav.getframerate()
        frames = wav.getnframes()
        requested = min(frames, SECONDS * rate)
        center = frames // 2 if call_offset is None else round(call_offset * rate)
        start = min(frames - requested, max(0, center - requested // 2))
        pcm = read_window(wav, start, requested)
        # A coarse detection timestamp can land in the export's silent padding.
        # Check adjacent windows in this same clip before calculating its single FFT tile.
        if call_offset is not None and np.max(np.abs(pcm)) < 32:
            seen = {start}
            for delta in (2, -2, 4, -4, 6, -6):
                nearby = min(frames - requested, max(0, start + delta * rate))
                if nearby in seen:
                    continue
                seen.add(nearby)
                candidate = read_window(wav, nearby, requested)
                if np.max(np.abs(candidate)) >= 32:
                    pcm = candidate
                    break
    return from_pcm(pcm / 32768, rate)
