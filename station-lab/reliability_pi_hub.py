#!/usr/bin/env python3
"""Exercise the installed Pi WLAN hub, its virtual panel and a newly recorded call."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import io
import hashlib
import json
from pathlib import Path
import struct
import time
import wave
from reliability_reboots import stable_gap, recovery_windows

HOST = "birdatlas.local"


def request(path, code=200, headers=None):
    connection = HTTPConnection(HOST, timeout=6)
    try:
        connection.request("GET", path, headers=headers or {})
        response = connection.getresponse()
        body = response.read(8 * 1024 * 1024 + 1)
        if response.status not in ((code,) if isinstance(code, int) else code):
            raise ValueError(f"{path} returned HTTP {response.status}")
        if len(body) > 8 * 1024 * 1024:
            raise ValueError(f"{path} exceeded the size limit")
        return body, response
    finally:
        connection.close()


def visit(prior_clip):
    started = time.monotonic()
    _, root = request("/", 302)
    if root.getheader("Location") != "/birds/atlas/settings.html":
        raise ValueError("Unexpected Pi portal landing page")
    for path, title in (("/birds/", b"Bird activity"), ("/birds/atlas/index.html", b"Species index"),
                        ("/birds/atlas/species/grhowl.html", b"Great Horned Owl"),
                        ("/birds/atlas/status.html", b"Station status"),
                        ("/birds/atlas/settings.html", b"Station settings")):
        if b"<title>" + title not in request(path)[0]:
            raise ValueError(f"{path} is missing its expected title")
    status = json.loads(request("/api/status")[0])
    model = status["model"]
    if "Raspberry Pi Zero 2 W" not in model:
        raise ValueError(f"Unexpected station model {model!r}")
    display_error = None
    panel = "unavailable"
    try:
        frame, display = request("/api/display/current.png", (200, 204))
        if display.status == 200 and not (frame.startswith(b"\x89PNG\r\n\x1a\n") and
                                          len(frame) >= 24 and struct.unpack(">II", frame[16:24]) == (32,128)):
            raise ValueError("Invalid virtual panel frame")
        panel = "awake" if frame else "asleep"
    except (ValueError, OSError, HTTPException) as exc:
        display_error = str(exc)
    activity = json.loads(request("/api/activity/day")[0])
    if activity["source"] != "station" or activity["state"] != "ready":
        raise ValueError("The Pi hub has no active recorder database")
    # Immediately after local midnight the previous day's clip is still playable.
    clip_id = next((row[3] for row in activity["rows"] if row[4]), prior_clip)
    if not isinstance(clip_id, int) or clip_id < 1:
        raise ValueError("The Pi hub reported no playable detection")
    path = f"/api/activity/recordings/{clip_id}"
    data, _ = request(path)
    with wave.open(io.BytesIO(data), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 48000) or audio.getnframes() < 1:
            raise ValueError("Unexpected WAV format")
        audio.setpos(audio.getnframes()-1)
        if len(audio.readframes(1)) != 2:
            raise ValueError("Incomplete WAV from the Pi")
    tail, partial = request(path, 206, {"Range": "bytes=-2"})
    if tail != data[-2:] or partial.getheader("Content-Range") != f"bytes {len(data)-2}-{len(data)-1}/{len(data)}":
        raise ValueError("Playback seek returned incorrect data")
    services = status.get("services", {})
    return dict(model=model, clip_id=clip_id, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                recorder=services.get("Recorder process"), audio=services.get("Audio watchdog"),
                panel=panel, display_error=display_error,
                latency_ms=round((time.monotonic()-started)*1000))


def fixture_health_error(row, seconds_without_new_clip):
    if row.get("recorder") != "Running":
        return f"Recorder reports {row.get('recorder')!r}"
    if row.get("audio") != "1 of 1 sources healthy":
        return f"Fixture audio reports {row.get('audio')!r}"
    if seconds_without_new_clip > 245:
        return f"No new playable recording for {seconds_without_new_clip:.0f} seconds"
    return None


def summarize_visits(rows, start, end, recoveries=()):
    pauses = recovery_windows(recoveries,"website_at")
    play_pauses = recovery_windows(recoveries,"playback_at")
    hours = []
    for lo in range(start, end, 3600):
        hi = min(lo+3600, end)
        period = [r for r in rows if lo <= r["due"] < hi]
        ok = [r for r in period if "clip_id" in r and not r.get("display_error") and not r.get("error")]
        ids = {r["clip_id"] for r in ok}
        planned = len(range(lo, hi, 60))
        changes = [lo]
        previous = None
        for row in ok:
            if previous != row["clip_id"]:
                changes.append(row["due"])
                previous = row["clip_id"]
        changes.append(hi)
        gap = max(b-a for a,b in zip(changes,changes[1:]))
        unexpected = 0
        for r in period:
            if "clip_id" in r and not r.get("display_error") and not r.get("error"):
                continue
            began = datetime.fromisoformat(r["utc"]).timestamp()
            if not any(began<=b and a<=r.get("finished",began) for a,b in pauses):
                unexpected += 1
        hours.append(dict(start=lo, planned=planned, successful=len(ok), distinct_recordings=len(ids),
                          longest_unchanged_s=gap,
                          unexpected=unexpected, passed={r["due"] for r in period}==set(range(lo,hi,60)) and not unexpected
                          and len(ids)>=min(planned,2) and stable_gap(changes,lo,hi,play_pauses)<=245))
    return dict(host=HOST, hours=hours, pi_hub_checks_passed=all(h["passed"] for h in hours))


def run(log, start, end, defer=False, plan=None, require_live=False):
    slots = json.loads(plan.read_text())["slots"] if plan else []
    checkpoints, checked = {}, set()
    prior_clip = None
    last_advance = start
    rows = []
    with log.open("x") as out:
        for due in range(start, end, 60):
            if time.time() > due + 58:
                continue
            while time.time() < due:
                time.sleep(min(30, due-time.time()))
            row = {"due": due, "utc": datetime.now(timezone.utc).isoformat()}
            try:
                row.update(visit(prior_clip))
                if prior_clip != row["clip_id"]:
                    last_advance = due
                prior_clip = row["clip_id"]
                if require_live:
                    issue = fixture_health_error(row, due - last_advance)
                    if issue:
                        row["error"] = issue
                for slot in slots:
                    if due < slot and time.time() < slot:
                        checkpoints[slot] = (prior_clip, row["sha256"])
                        break
                    if slot+120 <= due <= slot+360 and slot not in checked and slot in checkpoints:
                        ident, sha = checkpoints[slot]
                        # Wait for new audio before rereading the old clip from the recovered Pi.
                        if prior_clip>ident:
                            data, _ = request(f"/api/activity/recordings/{ident}")
                            row["prior_recording"] = dict(slot=slot,clip_id=ident,sha256=sha,
                                                         preserved=hashlib.sha256(data).hexdigest()==sha)
                            checked.add(slot)
                            break
            except (KeyError, TypeError, IndexError, OSError, HTTPException, EOFError, ValueError, wave.Error) as exc:
                row["error"] = str(exc)
            row["finished"] = time.time()
            print(json.dumps(row), file=out, flush=True)
            rows.append(row)
    result = summarize_visits(rows, start, end)
    if defer:
        result["requires_reboot_correlation"] = True
    log.with_suffix(".summary.json").write_text(json.dumps(result, indent=2)+"\n")
    return defer or result["pi_hub_checks_passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=int)
    parser.add_argument("--end", required=True, type=int)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--defer-verdict", action="store_true",help="score planned outages with the Pi logs after collection")
    parser.add_argument("--reboot-plan",type=Path,help="checkpoint a client-observed recording for each reboot")
    parser.add_argument("--require-live-recorder", action="store_true",
                        help="Check the fixture recorder, its one audio source and advancing playable clips")
    args = parser.parse_args()
    if args.end <= args.start:
        parser.error("end must follow start")
    raise SystemExit(0 if run(args.out, args.start, args.end, args.defer_verdict, args.reboot_plan,
                              args.require_live_recorder) else 1)
