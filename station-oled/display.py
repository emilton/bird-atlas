"""Render the field recorder's portrait interface into one-bit Pillow frames."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from typing import Optional

from PIL import Image, ImageDraw

from pixel_font import lettering
from wifi import WifiStatus


ROOT = Path(__file__).resolve().parent.parent
SIZE = (32, 128)
BOOT_SECONDS = 3
BOOT_PASSES = 3
FIRST_LISTEN_SECONDS = 60
NOTICE_SECONDS = 5
SLEEP_SECONDS = 25
WAKE_SECONDS = 5
FEATURE_SECONDS = 60
BOOT_ICON_Y = 6
ICON_Y = 4
RULE_GAP = 5
DIVIDER_Y = ICON_Y + 32 + 6
CLOCK_Y = DIVIDER_Y + 1 + RULE_GAP
LABEL_Y = CLOCK_Y + 11
LINE_HEIGHT = 9
LOWER_DIVIDER_Y = LABEL_Y + LINE_HEIGHT + 7 + RULE_GAP
SPECTRUM_Y = LOWER_DIVIDER_Y + 1 + RULE_GAP
CAPTION_Y = SPECTRUM_Y + 32 + 3
# RMS envelope of the opening 1.28 s of XC70185, in 40 ms bins.
CHICKADEE_SONG = (0, 0, 0, 0, 0, 1, 6, 6, 1, 4, 8, 10, 7, 7, 1, 1,
                  2, 7, 9, 11, 8, 3, 4, 6, 7, 9, 8, 4, 1, 0, 0, 0)


@dataclass(frozen=True)
class Report:
    id: int
    name: str
    code: str
    clock: str
    clip: str = ""
    call_offset: Optional[float] = None  # Detection time in seconds from the first WAV sample.


def write(frame, value, y, *, center=False, phase=0.0, ink=255):
    """Slide a too-wide line between its ends, holding each end for reading."""
    label = lettering(value)
    overflow = label.width - frame.width
    if overflow > 0:
        t = (phase * 12) % (2 * overflow + 24)
        offset = min(overflow, max(0, t - 12), max(0, 2 * overflow + 24 - t))
        x = -round(offset)
    else:
        x = -overflow // 2 if center else 0
    frame.paste(ink, (x, y), label)


@lru_cache(maxsize=256)
def name_lines(name):
    # Preserve a short hyphenated word. Split a long compound at its own hyphen.
    tokens = []
    for word in name.split():
        parts = re.findall(r"[^-]+-?", word) if lettering(word).width > SIZE[0] else [word]
        tokens.extend(parts or [word])
    lines = []
    current = ""
    for token in tokens:
        joined = current + ("" if current.endswith("-") or not current else " ") + token
        if current and lettering(joined).width > SIZE[0]:
            lines.append(current)
            current = token
        else:
            current = joined
    if current:
        lines.append(current)
    return lines


@lru_cache(maxsize=48)
def portrait(code):
    path = ROOT / "bird-emoji" / "oled" / (code + "-32.png")
    if code and path.is_file():
        with Image.open(path) as source:
            return source.convert("1")
    # An unillustrated species gets an explicit placeholder.
    badge = Image.new("1", (32, 32))
    draw = ImageDraw.Draw(badge)
    draw.ellipse((6, 6, 25, 25), outline=255)
    glyph = lettering("?").resize((6, 14), Image.Resampling.NEAREST)
    badge.paste(glyph, (13, 10), glyph)
    return badge


def base_frame(icon):
    frame = Image.new("1", SIZE)
    frame.paste(icon, (0, ICON_Y))
    draw = ImageDraw.Draw(frame)
    for y in (DIVIDER_Y, LOWER_DIVIDER_Y):
        draw.line((3, y, 28, y), fill=255)
    return frame


def startup(commit, local, model):
    frame = Image.new("1", SIZE)
    frame.paste(portrait("bkcchi"), (0, BOOT_ICON_Y))
    # A two-line wordmark gives the native pixel strokes twice their normal weight.
    for word, y in (("bird", 43), ("net/", 56)):
        label = lettering(word)
        large = label.resize((label.width * 2, label.height * 2), Image.Resampling.NEAREST)
        frame.paste(large, (1, y))
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((0, 75, 31, 94), radius=3, fill=255)
    write(frame, "Model", 77, center=True, ink=0)
    write(frame, "v" + model, 86, center=True, ink=0)
    write(frame, "Go build", 101, center=True)
    write(frame, commit[:7], 110, center=True)
    if local:
        write(frame, "local", 119, center=True)
    return frame


def boot_animation(cover):
    """Yield all three startup passes, using the same holds on the Pi and in previews."""
    wave = Image.new("1", (32, 32))
    draw = ImageDraw.Draw(wave)
    for x, height in enumerate(CHICKADEE_SONG):
        draw.line((x, 15 - height, x, 15 + height), fill=255)
    for _ in range(BOOT_PASSES):
        for x in range(0, 32, 2):
            frame = cover.copy()
            frame.paste(wave.crop((x, 0, 32, 32)), (x, BOOT_ICON_Y))
            if x:
                ImageDraw.Draw(frame).line((x, BOOT_ICON_Y + 1, x, BOOT_ICON_Y + 30), fill=255)
            yield frame, 400 if x == 0 else 60
        yield cover, BOOT_SECONDS * 1000 - 400 - 15 * 60


def screen_phase(now, listening_since, detected_at=None):
    """Return the phase and its monotonic deadline, independent of poll or frame rate."""
    cycle = SLEEP_SECONDS + WAKE_SECONDS
    if detected_at is not None:
        expiry = detected_at + FEATURE_SECONDS
        if now < expiry:
            return "bird", expiry
        # Start each post-detection cycle with the five-second listening screen.
        offset = (now - expiry) % cycle
        if offset < WAKE_SECONDS:
            return "listening", now - offset + WAKE_SECONDS
        return "off", now - offset + cycle
    first_end = listening_since + FIRST_LISTEN_SECONDS
    if now < first_end:
        return "listening", first_end
    notice_end = first_end + NOTICE_SECONDS
    if now < notice_end:
        return "notice", notice_end
    offset = (now - notice_end) % cycle
    if offset < SLEEP_SECONDS:
        return "off", now - offset + SLEEP_SECONDS
    return "listening", now - offset + cycle


@lru_cache(maxsize=2)
def microphone(pulse):
    icon = Image.new("1", (32, 32))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((11, 2, 20, 19), radius=4, outline=255, width=2)
    draw.arc((7, 8, 24, 24), 0, 180, fill=255, width=2)
    draw.line((15, 24, 15, 28), fill=255, width=2)
    draw.line((11, 28, 20, 28), fill=255, width=2)
    for x in (5, 26):
        draw.line((x, 9, x, 13), fill=255)
    if pulse:
        for x in (2, 29):
            draw.line((x, 7, x, 15), fill=255)
    return icon


@lru_cache(maxsize=128)
def name_pages(name):
    lines = name_lines(name)
    pages = []
    for i in range(0, len(lines), 2):
        page = lines[i:i + 2]
        extra = max(0, max(lettering(line).width for line in page) - SIZE[0])
        pages.append((page, max(2.5, 2 + extra / 12)))
    return pages


def clock_and_label(frame, clock, lines, phase=0.0, *, paged=False):
    # Keep the clock steady if the last page of a long name has just one line.
    offset = LINE_HEIGHT // 2 if len(lines) == 1 and not paged else 0
    write(frame, clock, CLOCK_Y + offset, center=True)
    for row, line in enumerate(lines):
        write(frame, line, LABEL_Y + offset + row * LINE_HEIGHT, center=True, phase=phase)


def network_footer(frame, wifi, phase):
    draw = ImageDraw.Draw(frame)
    y = SPECTRUM_Y + 6
    if wifi.mode == "offline":
        draw.line((10, y + 2, 21, y + 13), fill=255, width=2)
        draw.line((21, y + 2, 10, y + 13), fill=255, width=2)
    else:
        for index in range(4):
            x = 7 + 5 * index
            height = 3 * (index + 1) if index < wifi.bars else 1
            draw.rectangle((x, y + 13 - height, x + 2, y + 12), fill=255)
    write(frame, wifi.label, y + 19, center=True, phase=phase)


def monitor(report, *, current_clock, phase=0.0, feature_age=None, spectrum=None, wifi=WifiStatus()):
    """Compose the latest identification or the current listening state."""
    if report is not None and feature_age is not None:
        pages = name_pages(report.name)
        duration = sum(seconds for _, seconds in pages)
        if duration and feature_age < FEATURE_SECONDS:
            page_time = feature_age % duration
            for page, seconds in pages:
                if page_time < seconds:
                    break
                page_time -= seconds
            frame = base_frame(portrait(report.code))
            clock_and_label(frame, report.clock, page, page_time, paged=len(pages) > 1)
            if spectrum is not None:
                frame.paste(spectrum, (0, SPECTRUM_Y))
                write(frame, "Audio", CAPTION_Y, center=True)
            return frame
    frame = base_frame(microphone(int(phase * 2) % 3 != 0))
    clock_and_label(frame, current_clock, ["listening"])
    if wifi is not None:
        network_footer(frame, wifi, phase)
    return frame


def phase_frame(mode, report=None, *, current_clock, phase=0.0, feature_age=None, spectrum=None, wifi=WifiStatus()):
    """None requests panel sleep. Other phases provide a complete replacement image."""
    if mode == "off":
        return None
    if mode == "notice":
        frame = Image.new("1", SIZE)
        write(frame, "Screen", 53, center=True)
        off = lettering("OFF")
        off = off.resize((off.width * 2, off.height * 2), Image.Resampling.NEAREST)
        frame.paste(off, ((SIZE[0] - off.width) // 2, 65))
        return frame
    if mode == "waiting":
        frame = Image.new("1", SIZE)
        for i, word in enumerate(("Waiting", "for", "recorder")):
            write(frame, word, 48 + 10 * i, center=True)
        return frame
    return monitor(report if mode == "bird" else None, current_clock=current_clock, phase=phase,
                   feature_age=feature_age, spectrum=spectrum, wifi=wifi)


def panel_buffer(portrait_frame, rotation):
    """Adafruit accepts a native 128 × 32 frame, regardless of mounting."""
    return portrait_frame.transpose({90: Image.Transpose.ROTATE_90,
                                     270: Image.Transpose.ROTATE_270}[rotation])
