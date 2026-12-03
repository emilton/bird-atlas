#!/usr/bin/env python3
"""Request a one-time scheduled Pi reboot and verify recovery from independent evidence."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
import wave


def stable_gap(times, start, end, pauses=()):
    """Longest evidence gap on the measured clock, discounting only overlapping recovery."""
    points = sorted({start, end, *(t for t in times if start <= t <= end)})
    def active_length(left, right):
        return right-left-sum(max(0, min(right, b)-max(left, a)) for a,b in pauses)
    return round(max((active_length(a,b) for a,b in zip(points,points[1:])), default=0), 1)


def recovery_windows(events, field):
    return [(r["requested"], r[field]) for r in events if r.get(field) is not None]


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def checkpoint_clips(root, rows):
    """Hash finished WAVs while leaving the writer free to work on the newest call."""
    checkpoint = {}
    for ident, name in rows:
        path = root / name
        try:
            with wave.open(str(path), "rb") as clip:
                frames = clip.getnframes()
                if not frames:
                    continue
                clip.setpos(frames - 1)
                if len(clip.readframes(1)) != clip.getsampwidth() * clip.getnchannels():
                    continue
            checkpoint[str(ident)] = [name, digest(path)]
        except (FileNotFoundError, EOFError, wave.Error):
            continue
        if len(checkpoint) == 3:
            break
    return checkpoint


def write_receipt(path, data):
    with path.open("x") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fixture_processes(unit):
    group = subprocess.check_output(["systemctl", "--user", "show", unit,
                                     "--property=ControlGroup", "--value"], text=True).strip()
    if not group.startswith("/") or Path(group).name != unit:
        raise RuntimeError("The fixture has no matching service control group")
    pids = (Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs").read_text().split()
    found = {}
    for pid in pids:
        try:
            found[pid] = Path(f"/proc/{pid}/comm").read_text().strip()
        except FileNotFoundError:
            continue
    if "birdnet-go" not in found.values():
        raise RuntimeError("The target service has no running BirdNET recorder")
    return found


def dispatch(planfile):
    plan = json.loads(planfile.read_text())
    now = time.time()
    due = [s for s in plan["slots"] if 0 <= now-s <= 90]
    if len(due) != 1 or not plan["start"] < now < plan["end"]:
        raise SystemExit("Outside a scheduled reboot slot")
    if "Raspberry Pi Zero 2 W" not in Path("/proc/device-tree/model").read_text():
        raise SystemExit("Unexpected hardware")
    subprocess.run(["systemctl","--user","is-active","--quiet",plan["fixture_unit"]], check=True)
    out = planfile.parent/"overnight"
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if (out/"last-boot").read_text().strip() != boot:
        raise SystemExit("The overnight fixture has not started on this boot")
    state = out/"state"
    stop_file = out/"reboot-injections-stopped.txt"
    if stop_file.exists():
        raise SystemExit(stop_file.read_text())
    def stop(reason):
        stop_file.write_text(reason+"\n")
        raise SystemExit(reason)
    if os.statvfs("/").f_flag & os.ST_RDONLY or int(Path("/sys/fs/ext4/mmcblk0p2/errors_count").read_text()) > plan["ext4_baseline"]:
        stop("Root filesystem is read-only or ext4 reported new errors")
    disk_log = subprocess.check_output(["journalctl","-b","-k","-q","--no-pager"],text=True).lower()
    if any(text in disk_log for text in ("buffer i/o error","ext4-fs error","mmcblk0: error","i/o error, dev mmcblk0")):
        stop("Kernel reported a storage error")
    markers = out/"reboot-events"
    old = sorted(markers.glob("*.json"))
    prev = json.loads(old[-1].read_text()) if old else None
    if prev and prev["boot"] == boot:
        stop("The preceding command did not produce a new boot")

    with closing(sqlite3.connect((state/"observations.db").as_uri()+"?mode=ro", uri=True)) as con:
        con.execute("BEGIN")
        if con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            stop("SQLite quick_check failed")
        high, latest = con.execute("SELECT max(id),max(detected_at) FROM detections").fetchone()
        if not latest or not 0 <= time.time()-latest <= 184 or (prev and high<=prev["max_id"]):
            raise SystemExit("Waiting for recent recorder progress")
        if prev:
            for ident, (name, sha) in prev["clips"].items():
                row = con.execute("SELECT clip_name FROM detections WHERE id=?",(int(ident),)).fetchone()
                path = state/"clips"/name
                if row!=(name,) or not path.exists() or digest(path)!=sha:
                    stop("A previously committed recording changed or disappeared")
        rows = list(con.execute("SELECT id,clip_name FROM detections WHERE clip_name IS NOT NULL "
                                "AND clip_name != '' ORDER BY id DESC LIMIT 12"))
    checkpoint = checkpoint_clips(state/"clips", rows)
    if len(checkpoint) != 3:
        raise SystemExit("Fewer than three complete fixture recordings available to checkpoint")
    markers.mkdir(mode=0o700, exist_ok=True)
    path = markers/f"{due[0]}.json"
    mode = plan.get("fault_mode", "graceful")
    if mode not in ("graceful", "kill-fixture-then-reboot"):
        raise ValueError(f"Unknown reboot mode {mode}")
    abrupt = mode == "kill-fixture-then-reboot"
    processes = fixture_processes(plan["fixture_unit"]) if abrupt else {}
    reboot = ["sudo", "-n", "/usr/bin/systemctl", "reboot"]
    # Exclusive creation prevents duplicate injections after clock adjustments.
    write_receipt(path, dict(slot=due[0], requested=time.time(), boot=boot, max_id=high,
                             clips=checkpoint, fault_mode=mode, target_processes=processes))
    if abrupt:
        kill = subprocess.run(["systemctl", "--user", "kill", "--kill-whom=all", "--signal=SIGKILL",
                               plan["fixture_unit"]])
        if kill.returncode:
            write_receipt(path.with_suffix(".error"), {"kill_exit": kill.returncode})
            raise SystemExit(kill.returncode)
        write_receipt(path.with_suffix(".kill"), {"delivered": time.time(), "signal": "SIGKILL"})
    result = subprocess.run(reboot + (["--force"] if abrupt else []))
    if result.returncode:
        write_receipt(path.with_suffix(".error"), {"reboot_exit": result.returncode})
        if abrupt:
            subprocess.run(reboot, check=True)  # Restore the killed fixture on a normal boot.
        raise SystemExit(result.returncode)


def station_recoveries(out, plan, screens, feed, linked, expected):
    """Match each dispatch to its successor boot and new saved audio before excusing downtime."""
    failures, evidence, markers = [], [], {}
    for slot in plan["slots"]:
        p = out/"reboot-events"/f"{slot}.json"
        try:
            item = json.loads(p.read_text())
            if item["slot"] != slot or not 0 <= item["requested"]-slot <= 95 or not item["clips"] or p.with_suffix(".error").exists():
                raise ValueError("invalid dispatch")
            if plan.get("fault_mode") == "kill-fixture-then-reboot":
                kill = json.loads(p.with_suffix(".kill").read_text())
                if (item.get("fault_mode") != plan["fault_mode"] or kill["signal"] != "SIGKILL"
                        or "birdnet-go" not in item["target_processes"].values()
                        or not 0 <= kill["delivered"] - item["requested"] <= 15):
                    raise ValueError("missing evidence of abrupt termination")
            markers[slot] = item
        except (OSError, ValueError, KeyError, TypeError):
            failures.append(f"Missing or unsuccessful reboot command at epoch {slot}")
    observed = {r[1] for r in screens}
    last = (out/"last-boot").read_text().strip() if (out/"last-boot").exists() else None
    chain = [markers[s]["boot"] for s in plan["slots"] if s in markers]+[last]
    if len(set(chain)) != len(plan["slots"])+1 or set(chain) != observed:
        failures.append("Observed boot IDs do not match the complete commanded reboot sequence")
    catalog = {r[3]:r[4] for r in linked}
    dispatched = [s for s in plan["slots"] if s in markers]
    for i,slot in enumerate(dispatched):
        m = markers[slot]
        t = m["requested"]
        nxt = markers[dispatched[i+1]]["requested"] if i+1 < len(dispatched) else plan["end"]
        following = {r[1] for r in screens if t < r[0] < nxt and r[1] != m["boot"]}
        after = following.pop() if len(following) == 1 else None
        if after is None:
            failures.append(f"Reboot {slot}: no unique successor boot in station telemetry")
        item = dict(slot=slot,requested=t,boot_before=m["boot"],boot_after=after,max_id=m["max_id"])
        evidence.append(item)
        if plan.get("fault_mode") == "kill-fixture-then-reboot":
            storage = out / (after or "missing-boot") / "storage-start.json"
            try:
                receipt = json.loads(storage.read_text())
                recovered = receipt["checked_existing_database"] and receipt["previous"] == "running"
            except (OSError, ValueError, KeyError):
                recovered = False
            item.update(fault_mode=plan["fault_mode"], target_processes=m["target_processes"],
                        startup_database_check=recovered)
            if not recovered:
                failures.append(f"Missing successful unclean-start database recovery for {slot}")
        if m["boot"] == after or not any(r[1]==m["boot"] and t-35 <= r[0] <= t for r in screens):
            failures.append(f"Missing healthy pre-reboot evidence or unchanged boot for {slot}")
            continue
        samples = [r for r in screens if r[1]==after and t < r[0] < (nxt or plan["end"])]
        item["station_at"] = min((r[0] for r in samples), default=None)
        item["home_at"] = min((r[0] for r in samples if r[3]=="home"), default=None)
        item["frame_at"] = min((r[0] for r in samples if r[2].get("state") in ("awake","asleep")
                               and 0 <= r[2].get("age_s",99) <= 10), default=None)
        item["feed_at"] = min((ts for b,ts in feed if b==after and t < ts < (nxt or plan["end"])), default=None)
        item["call_at"] = min((ts for ts,name,valid,ident,_ in linked if ident>m["max_id"] and valid
                              and name in expected and item["feed_at"] is not None
                              and item["feed_at"]-5 <= ts < (nxt or plan["end"])), default=None)
        for field,limit in (("station_at",180),("home_at",180),("frame_at",180),("feed_at",180),("call_at",300)):
            if item[field] is None or not 0 <= item[field]-t <= limit:
                failures.append(f"Reboot {slot}: {field} exceeded {limit}s or lacked evidence")
        preserved = True
        for ident,(name,sha) in m["clips"].items():
            try:
                if catalog.get(int(ident)) != name or digest(out/"state"/"clips"/name) != sha:
                    preserved = False
            except OSError:
                preserved = False
        item.update(clips_checked=len(m["clips"]),clips_preserved=preserved)
        if not preserved:
            failures.append(f"Committed recording changed after reboot {slot}")
    return evidence, failures


def external_recoveries(events, probes, visits):
    """Find actual client outages and the first successful full visit to a fresh post-boot clip."""
    from datetime import datetime
    failures = []
    for item in events:
        t = item["requested"]
        wi = [(datetime.fromisoformat(r["utc"]).timestamp(), r.get("mode")=="home" and r.get("status")==200) for r in probes]
        first_loss = min((s for s,ok in wi if not ok and t<=s<=t+180), default=None)
        item["wifi_at"] = min((s for s,ok in wi if ok and first_loss is not None and first_loss<s<=t+180), default=None)
        boot = item.get("station_at")
        good = [r for r in visits if "clip_id" in r and not r.get("display_error") and not r.get("error") and boot is not None
                and boot <= r["due"] <= t+300]
        def finished(row):
            return datetime.fromisoformat(row["utc"]).timestamp()+row.get("latency_ms",0)/1000
        item["website_at"] = min((finished(r) for r in good), default=None)
        item["playback_at"] = min((finished(r) for r in good if r["clip_id"] > item["max_id"]
                                  and item.get("feed_at") is not None and r["due"] >= item["feed_at"]), default=None)
        if item["wifi_at"] is None:
            failures.append(f"Wi-Fi loss and recovery within 180s unverified for {item['slot']}")
        if item["playback_at"] is None or item["playback_at"]-t>300:
            failures.append(f"New playable Pi hub recording within 300s unverified for {item['slot']}")
    return failures


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    dispatch(parser.parse_args().plan.resolve())
