"""Make a contact sheet and an animated replay from the device's actual frames."""
import argparse
from dataclasses import replace
from functools import lru_cache
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from display import (BOOT_PASSES, BOOT_SECONDS, FEATURE_SECONDS, FIRST_LISTEN_SECONDS, NOTICE_SECONDS,
                     ROOT, SLEEP_SECONDS, WAKE_SECONDS, Report, boot_animation, monitor,
                     phase_frame, screen_phase)
from spectrogram import SECONDS, from_pcm
from station import REFERENCE_BUILD, boot_frame
from wifi import WifiStatus


OUTPUT = ROOT / "output/station-oled"
SAMPLE = [
    (Report(1, "Blue Jay", "blujay", "07:41"), 1),
    (Report(2, "Northern Cardinal", "norcar", "07:43"), 12),
    (Report(3, "Belted Kingfisher", "belkin1", "07:48"), 2),
]
PAPER = "#f4f1e8"
INK = "#192b26"
MUTED = "#53665b"


def enlarged(frame, scale):
    return ImageOps.colorize(frame.convert("L"), "#070a09", "#f6f8f5").resize(
        (frame.width * scale, frame.height * scale), Image.Resampling.NEAREST)


@lru_cache(maxsize=24)
def font(size, serif=False):
    fonts = (("/System/Library/Fonts/Supplemental/Georgia.ttf", "DejaVuSerif.ttf") if serif
             else ("/System/Library/Fonts/Helvetica.ttc", "DejaVuSans.ttf"))
    for path in fonts:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def sheet(views):
    scale = 4
    margin, pitch = 38, 166
    sheet = Image.new("RGB", (margin * 2 + pitch * len(views) - 24, 711), PAPER)
    draw = ImageDraw.Draw(sheet)
    draw.text((margin, 25), "BirdNET in portrait", font=font(42, True), fill=INK)
    right = sheet.width - margin
    draw.text((right, 36), "ADAFRUIT  #4567", font=font(13), anchor="ra", fill=MUTED)
    draw.text((right, 56), "32 × 128 px   /   monochrome", font=font(14), anchor="ra", fill=INK)
    draw.line((margin, 92, right, 92), fill="#b8c1b4")
    for i, (caption, frame) in enumerate(views):
        x = margin + pitch * i
        y = 140
        draw.text((x, 110), caption, font=font(18), fill=INK)
        active = enlarged(frame, scale)
        draw.rounded_rectangle((x, y, x + 141, y + active.height + 13),
                               radius=6, fill="#222a26", outline="#38443d", width=2)
        sheet.paste(active, (x + 7, y + 7))
    draw.text((margin, 684), "Call plots   /   2 seconds left to right   ·   0–8 kHz bottom to top",
              font=font(14), fill=MUTED)
    draw.text((right, 684), "Example times and Wi-Fi", anchor="ra", font=font(14), fill=MUTED)
    return sheet


def example_tile(bird, start, ffmpeg):
    audio = ROOT / "field-guide/media/audio" / (bird.code + ".mp3")
    raw = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-ss", str(start), "-i", str(audio),
                                   "-t", str(SECONDS), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
    if len(raw) != SECONDS * 16000 * 2:
        raise ValueError(f"Incomplete two-second example for {bird.name}")
    return from_pcm(np.frombuffer(raw, "<i2").astype(np.float32) / 32768, 16000)


def replay_card(frame, seconds, speed, title, note, interval, remaining):
    card = Image.new("RGB", (522, 474), PAPER)
    draw = ImageDraw.Draw(card)
    draw.text((24, 17), "BirdNET  /  Field recorder", font=font(19, True), fill=INK)
    draw.text((498, 22), f"{speed}× playback", anchor="ra", font=font(14), fill=MUTED)
    draw.line((24, 48, 498, 48), fill="#b8c1b4")
    draw.rounded_rectangle((24, 65, 134, 463), radius=8, fill="#222a26", outline="#38443d", width=2)
    if frame is None:
        draw.rectangle((31, 72, 126, 455), fill="#070a09")
    else:
        card.paste(enlarged(frame, 3), (31, 72))

    x = 166
    minutes, secs = divmod(int(seconds), 60)
    draw.text((x, 115), "STATION TIME", font=font(12), fill=MUTED)
    draw.text((x, 134), f"{minutes:02}:{secs:02}", font=font(40), fill=INK)
    draw.line((x, 198, 498, 198), fill="#b8c1b4")
    draw.text((x, 220), title, font=font(30, True), fill=INK)
    draw.multiline_text((x, 271), note, font=font(18), fill=MUTED, spacing=5)
    draw.rounded_rectangle((x, 377, 495, 382), radius=2, fill="#d4d9cd")
    width = round(329 * (interval - remaining) / interval)
    if width > 0:
        draw.rounded_rectangle((x, 377, x + width, 382), radius=2, fill="#366950")
    draw.text((x, 393), f"{int(np.ceil(remaining))} s left", font=font(15), fill=INK)
    return card.convert("P", palette=Image.Palette.ADAPTIVE, colors=96)


def save_replay(launch, tiles):
    frames, durations = [], []
    elapsed = 0
    for frame, ms in launch:
        passed, inside = divmod(elapsed, 1000 * BOOT_SECONDS)
        frames.append(replay_card(frame, elapsed / 1000, 2, "Startup",
                                  f"Chickadee reveal\nPass {passed + 1} of {BOOT_PASSES}",
                                  BOOT_SECONDS, BOOT_SECONDS - inside / 1000))
        durations.append(ms // 2)
        elapsed += ms

    start = elapsed // 1000
    first_sleep = start + FIRST_LISTEN_SECONDS + NOTICE_SECONDS
    jay_at = first_sleep + SLEEP_SECONDS + WAKE_SECONDS + 8
    cardinal_at = jay_at + 25
    events = {jay_at: SAMPLE[0][0], cardinal_at: SAMPLE[1][0]}
    report = detected = None
    end = cardinal_at + FEATURE_SECONDS + 2 * (WAKE_SECONDS + SLEEP_SECONDS) + WAKE_SECONDS
    for now in range(start, end):
        hour, minute = divmod(7 * 60 + 40 + now // 60, 60)
        clock = f"{hour:02}:{minute:02}"
        if now in events:
            report, detected = replace(events[now], clock=clock), now
        wifi = WifiStatus("hotspot") if now < first_sleep else WifiStatus("offline")
        mode, until = screen_phase(now, start, detected)
        frame = phase_frame(mode, report, current_clock=clock, phase=now - start,
                            feature_age=None if detected is None else now - detected,
                            spectrum=tiles[report.code] if mode == "bird" else None, wifi=wifi)
        if mode == "bird":
            title, interval = report.name, FEATURE_SECONDS
            note = ("Call detected.\nThe OLED wakes up." if detected == jay_at
                    else "Replaces Blue Jay.\nA fresh 60 seconds.")
        elif mode == "notice":
            title, note, interval = "Screen OFF", "Five seconds before\nthe first sleep.", NOTICE_SECONDS
        elif mode == "off":
            title, note, interval = "Display asleep", "The station is still\nlistening for birds.", SLEEP_SECONDS
        elif now < first_sleep:
            title, note, interval = "First listen", "One full minute awake.\nLocal hotspot · full bars.", FIRST_LISTEN_SECONDS
        else:
            title, note, interval = "Listening", "Five seconds awake.\nWi-Fi disconnected.", WAKE_SECONDS
        frames.append(replay_card(frame, now, 10, title, note, interval, until - now))
        durations.append(100)

    frames[0].save(OUTPUT / "portrait-replay.gif", save_all=True, append_images=frames[1:],
                   duration=durations, loop=0, optimize=True, disposal=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="decoder for the field guide MP3s")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    boot = boot_frame(REFERENCE_BUILD, "2.4")
    home = WifiStatus("client", "Oak Lane", -64)
    hotspot = WifiStatus("hotspot")
    views = [("Startup", boot),
             ("Home Wi-Fi", monitor(None, current_clock="07:40", phase=0.5, wifi=home)),
             ("Local hotspot", monitor(None, current_clock="07:49", phase=0.5, wifi=hotspot)),
             ("Disconnected", monitor(None, current_clock="07:50", phase=0.5, wifi=WifiStatus("offline")))]
    launch = list(boot_animation(boot))
    tiles = {}
    for bird, start in SAMPLE:
        tile = example_tile(bird, start, args.ffmpeg)
        tiles[bird.code] = tile
        frame = monitor(bird, current_clock=bird.clock, feature_age=0, spectrum=tile)
        views.append((bird.name, frame))
        if bird.code == "norcar":
            tile.save(OUTPUT / "northern-cardinal-spectrogram-32.png")
    sheet(views).save(OUTPUT / "portrait-examples.png", optimize=True)
    launch_views = [sheet([("Startup", frame), *views[1:]]).convert("P", palette=Image.Palette.ADAPTIVE)
                    for frame, _ in launch]
    launch_views[0].save(OUTPUT / "launch-preview.gif", save_all=True, append_images=launch_views[1:],
                         duration=[ms for _, ms in launch], loop=0, optimize=True, disposal=1)
    save_replay(launch, tiles)


if __name__ == "__main__":
    main()
