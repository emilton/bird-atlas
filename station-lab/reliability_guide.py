"""Browse the Pi's offline species index and play a reference MP3 in Firefox."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


INDEX = "http://birdatlas.local/birds/atlas/index.html"
BIRDS = ("grhowl", "blujay", "norcar", "amerob", "bkcchi", "houfin")
HTTP = build_opener(ProxyHandler({}))
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"


def command(url, method="GET", data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = Request(url, data=body, method=method, headers={"Content-Type": "application/json"})
    try:
        with HTTP.open(req, timeout=35) as response:
            return json.load(response)["value"]
    except HTTPError as exc:
        with exc:
            raise RuntimeError(exc.read(2048).decode(errors="replace")) from exc


@contextmanager
def firefox():
    with tempfile.TemporaryDirectory() as directory:
        log = Path(directory) / "driver.log"
        with log.open("w") as stream:
            driver = subprocess.Popen(["geckodriver", "--host", "127.0.0.1", "--port", "0"],
                                      stdout=stream, stderr=subprocess.STDOUT)
        session = None
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                message = log.read_text(errors="replace")
                port = re.search(r"Listening on 127\.0\.0\.1:(\d+)", message)
                if port:
                    break
                if driver.poll() is not None:
                    raise RuntimeError("WebDriver exited: " + message[-800:])
                time.sleep(.15)
            else:
                raise TimeoutError("WebDriver did not start")
            root = "http://127.0.0.1:" + port[1] + "/session"
            options = {"args": ["-headless"]}
            caps = {"browserName": "firefox", "moz:firefoxOptions": options,
                    "timeouts": {"pageLoad": 20000, "script": 15000, "implicit": 3000}}
            session = root + "/" + command(root, "POST", {"capabilities": {"alwaysMatch": caps}})["sessionId"]
            yield session
        finally:
            try:
                if session:
                    command(session, "DELETE")
            finally:
                driver.terminate()
                try:
                    driver.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    driver.kill()
                    driver.wait()


def visit(code):
    with firefox() as session:
        def post(path, **payload):
            return command(session + path, "POST", payload)

        post("/url", url=INDEX)
        link = post("/element", using="css selector", value=f'a[href*="species/{code}.html"]')
        post("/element/" + link[ELEMENT] + "/click")
        expected = INDEX.rsplit("/", 1)[0] + "/species/" + code + ".html"
        if command(session + "/url").partition("?")[0] != expected:
            raise ValueError("The species link did not open the expected Pi article")

        xy = post("/execute/sync", args=[], script="""
            const audio = document.querySelector('#voice audio[controls]');
            if (!audio) throw Error('Reference player missing');
            audio.muted = true;
            audio.scrollIntoView({block: 'center'});
            const box = audio.getBoundingClientRect();
            return {x: Math.round(box.left + 16), y: Math.round(box.top + box.height / 2)};
        """)
        post("/actions", actions=[{"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"},
             "actions": [{"type": "pointerMove", "duration": 0, "origin": "viewport", **xy},
                         {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]}])
        result = post("/execute/async", args=[], script="""
            const done = arguments[arguments.length - 1], a = document.querySelector('#voice audio');
            const started = performance.now();
            const poll = setInterval(() => {
                const advanced = a.currentTime >= 4 || (a.ended && a.currentTime > 0);
                if (!advanced && !a.error && performance.now() - started < 11000) return;
                clearInterval(poll);
                const ok = advanced && !a.error && (!a.paused || a.ended) && Number.isFinite(a.duration);
                const result = {article: location.href, title: document.title, recording: a.currentSrc,
                    played_s: a.currentTime, duration_s: a.duration, ok,
                    error: a.error?.message || (ok ? null : 'Playback clock did not advance')};
                a.pause();
                done(result);
            }, 150);
        """)
        if result["recording"] != expected.rsplit("/", 1)[0] + "/audio/" + code + ".mp3":
            result.update(ok=False, error="Unexpected reference recording")
        return result


def run(start, end, interval, out):
    successes = 0
    slots = range(start, end, interval)
    with out.open("x", buffering=1) as stream:
        for number, due in enumerate(slots):
            while time.time() < due:
                time.sleep(max(0, min(10, due - time.time())))
            code = BIRDS[number % len(BIRDS)]
            row = {"scheduled": due, "utc": datetime.now(timezone.utc).isoformat(), "species": code}
            try:
                if time.time() >= min(due + interval, end):
                    raise TimeoutError("Missed scheduled visit")
                row.update(visit(code))
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                row.update(ok=False, error=str(exc))
            row["finished"] = time.time()
            print(json.dumps(row, allow_nan=False), file=stream)
            successes += row["ok"]
    summary = dict(planned=len(slots), played=successes, missed_or_failed=len(slots) - successes)
    out.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return successes == len(slots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start", type=int, default=int(time.time()))
    parser.add_argument("--end", type=int, help="Exclusive epoch deadline. Omit for a single visit.")
    parser.add_argument("--interval", type=int, default=900, help="Seconds between visits (default 900).")
    args = parser.parse_args()
    end = args.end if args.end is not None else args.start + args.interval
    if args.interval < 1 or end <= args.start:
        parser.error("Provide a positive interval and an end after the start")
    raise SystemExit(0 if run(args.start, end, args.interval, args.out) else 1)
