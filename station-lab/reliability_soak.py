#!/usr/bin/env python3
"""Review each measured hour of a simulated audio and display soak, including missing evidence."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from reliability_reboots import stable_gap, recovery_windows, station_recoveries


def epoch(value):
    return datetime.fromisoformat(value).timestamp()


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def longest_gap(times, start, end):
    last = start
    longest = 0
    for instant in sorted(times):
        longest = max(longest, instant - last)
        last = instant
    return round(max(longest, end - last), 1)


def summarize_client(log, start, end, recoveries=()):
    pauses = recovery_windows(recoveries, "wifi_at")
    probes, invalid = [], []
    for n, line in enumerate(log.read_text().splitlines(), 1):
        try:
            row = json.loads(line)
            epoch(row["utc"])
            if row.get("status") == 200:
                int(row["latency_ms"])
            probes.append(row)
        except (AttributeError, KeyError, TypeError, ValueError):
            invalid.append(n)
    hours = []
    healthy = []
    for lo in range(start, end, 3600):
        hi = min(lo + 3600, end)
        period = [p for p in probes if lo <= epoch(p["utc"]) < hi]
        ok = [p for p in period if p.get("status") == 200 and p.get("mode") == "home"]
        times = [epoch(p["utc"]) for p in ok]
        healthy.extend(times)
        latencies = sorted(p["latency_ms"] for p in ok)
        hours.append(dict(start_utc=utc(lo), attempts=len(period), successful_responses=len(ok),
                          failures=len(period)-len(ok),
                          unexpected=sum(not any(a<=epoch(p["utc"])<=b for a,b in pauses)
                                         for p in period if p not in ok),
                          longest_success_gap_s=longest_gap(times,lo,hi),
                          p95_ms=latencies[(95*len(latencies)-1)//100] if latencies else None))
    longest = longest_gap(healthy,start,end)
    return dict(start_utc=utc(start), end_utc=utc(end), hours=hours, longest_success_gap_s=longest,
                invalid_lines=invalid, client_checks_passed=not invalid and stable_gap(healthy,start,end,pauses)<=25
                and all(h["unexpected"] == 0 for h in hours))


def summarize(out, start, end, expected, allow_network_changes=False):
    screens, feeding, resources = [], [], []
    read_errors = []
    plan_file = out.parent/(out.name+"-reboots.json")
    plan = json.loads(plan_file.read_text()) if plan_file.is_file() else None
    by_boot_feed, disk, cpu = [], {}, {}
    ext4_counts, root_readonly, missing_sd = [], 0, 0
    restarts = {}
    station_uptime = {}
    memory_samples = []
    missing_service_samples = 0
    for file in sorted(out.glob("*/station.jsonl")):
        with file.open() as stream:
            for n, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                    if "boot_id" in row:
                        t = epoch(row["utc"])
                        if start <= t <= end:
                            if not row.get("services"):
                                missing_service_samples += 1
                            for block in row.get("services") or []:
                                unit = dict(prop.split("=",1) for prop in block.splitlines() if "=" in prop)
                                if "NRestarts" in unit:
                                    key = (row["boot_id"], unit["Id"])
                                    count = int(unit["NRestarts"])
                                    low, high = restarts.get(key, (count,count))
                                    restarts[key] = min(low,count), max(high,count)
                            boot = row["boot_id"]
                            if row.get("free_outside_cma_kib") is not None and row.get("zram_physical_kib") is not None:
                                memory_samples.append((t, row["free_outside_cma_kib"]/1024,
                                                       row["zram_physical_kib"]/1024))
                            if row.get("uptime") is not None:
                                station_uptime[t] = (boot, float(row["uptime"]))
                            ticks = list(map(int,row.get("cpu_ticks","").split()[1:9]))
                            if len(ticks)==8:
                                cpu.setdefault(boot,[]).append((t,sum(ticks),ticks[3]+ticks[4]))
                            if row.get("sd_sectors_written") is not None and str(row.get("ext4_errors","")).isdigit():
                                disk.setdefault(boot,[]).append((t,row["sd_sectors_written"]))
                                ext4_counts.append(int(row["ext4_errors"]))
                                root_readonly += int(row["root_readonly"])
                            else:
                                missing_sd += 1
                            screens.append((t, row["boot_id"], row["display"] or {}, row["mode"],
                                            row["oom_kill"], row["throttled"], int(row["temp_mc"])/1000,
                                            row["avail_kib"]/1024, row["free_mib"]))
                except (KeyError, ValueError, TypeError):
                    read_errors.append([str(file.relative_to(out)), n])
    for file in sorted(out.glob("*/host.csv")):
        if file.parent == out / "state":
            continue  # After shutdown, state/host.csv is also archived in its boot directory.
        previous = 0
        with file.open() as stream:
            for n, row in enumerate(csv.DictReader(stream), 2):
                try:
                    t, pcm = epoch(row["utc"]), int(row["feed_pcm_bytes"])
                    if start <= t <= end:
                        resources.append((t, float(row["mem_available_mib"]), float(row["swap_used_mib"]),
                                          float(row["daemon_rss_mib"]) if row["daemon_rss_mib"] else None))
                        if pcm > previous:
                            feeding.append(t)
                            by_boot_feed.append((file.parent.name,t))
                    previous = pcm
                except (KeyError, TypeError, ValueError):
                    read_errors.append([str(file.relative_to(out)), n])
    screens.sort(key=lambda row: row[0])
    state = out / "state"
    linked = []
    obs = state / "observations.csv"
    if obs.is_file():
        with obs.open() as stream:
            for line, row in enumerate(csv.DictReader(stream), 2):
                try:
                    linked.append((int(row["detected_at"]), row["scientific_name"], row["valid_wav"]=="True",
                                   int(row["id"]),row["clip_name"]))
                except (TypeError, KeyError, ValueError):
                    read_errors.append([str(obs.relative_to(out)), line])
    db = state / "observations.db"
    integrity = None
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
                integrity = [r[0] for r in con.execute("PRAGMA quick_check")]
        except sqlite3.Error as exc:
            integrity = [str(exc)]
    recovery, reboot_failures = station_recoveries(out,plan,screens,by_boot_feed,linked,expected) if plan else ([],[])
    def gap(times, lo, hi, field):
        return stable_gap(times,lo,hi,recovery_windows(recovery,field))
    def station_gap(times, lo, hi):
        # Wall time connects different boots to the observer. Within a boot use Linux uptime
        # to avoid scoring an NTP step as a stalled sampler. Preserve uncovered window edges.
        points = sorted({lo, hi, *times})
        gaps = []
        for left, right in zip(points, points[1:]):
            a, b = station_uptime.get(left), station_uptime.get(right)
            if a and b and a[0] == b[0] and b[1] >= a[1]:
                gaps.append(b[1] - a[1])
            else:
                gaps.append(gap([], left, right, "station_at"))
        return round(max(gaps, default=0), 1)
    full_integrity, fk_errors = None, None
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as con:
                full_integrity = [r[0] for r in con.execute("PRAGMA integrity_check")]
                fk_errors = sum(1 for _ in con.execute("PRAGMA foreign_key_check"))
        except sqlite3.Error as exc:
            full_integrity = [str(exc)]
    # Scan the measured interval only; pre-window startup is kept separately in the raw journals.
    incidents = {}
    sd_errors = []
    signatures = ("traceback (most recent call last)", "failed with result", "oom-kill",
                  "out of memory", "under-voltage detected", "i/o error", "ext4-fs error", "mmcblk0: error", "remounting filesystem read-only")
    for journal in out.glob("*/*.journal"):
        with journal.open(errors="replace") as stream:
            for line in stream:
                try:
                    stamp = epoch(line.split(" ",1)[0])
                except (IndexError, ValueError):
                    continue
                if start <= stamp < end:
                    if journal.name == "kernel.journal" and "I/O error, dev mmcblk0" in line:
                        sd_errors.append({"boot_id": journal.parent.name, "message": line.strip()})
                    for signature in signatures:
                        if signature in line.lower():
                            incidents[signature] = incidents.get(signature,0) + 1
    hours = []
    for lo in range(start, end, 3600):
        hi = min(lo + 3600, end)
        samples = [r for r in screens if lo <= r[0] < hi]
        visits = [r for r in linked if lo <= r[0] < hi]
        valid = [r for r in visits if r[1] in expected and r[2]]
        host = sorted(r for r in resources if lo <= r[0] < hi)
        memory = [r for r in memory_samples if lo <= r[0] < hi]
        frames = [r[2] for r in samples]
        fresh = [r[0] for r in samples if r[2].get("state") in ("awake", "asleep")
                 and 0 <= r[2].get("age_s", 99) <= 10]
        tick_total = idle_total = sectors = 0
        for series in cpu.values():
            for a,b in zip(series,series[1:]):
                if lo <= b[0] < hi and b[1] >= a[1]:
                    tick_total += b[1]-a[1]
                    idle_total += b[2]-a[2]
        for series in disk.values():
            sectors += sum(max(0,b[1]-a[1]) for a,b in zip(series,series[1:]) if lo<=b[0]<hi)
        hours.append(dict(start_utc=utc(lo), samples=len(samples), detections=len(visits),
                          mean_busy_cpu_pct=round(100*(1-idle_total/tick_total),1) if tick_total else None,
                          sd_write_mib=round(sectors/2048,2) if disk else None,
                          readable=sum(r[2] for r in visits), expected_species=sorted({r[1] for r in valid}),
                          missing_expected_species=sorted(expected - {r[1] for r in valid}),
                          min_available_mib=min((r[1] for r in host), default=None),
                          min_free_outside_cma_mib=min((round(r[1], 1) for r in memory), default=None),
                          peak_physical_zram_mib=max((round(r[2], 1) for r in memory), default=None),
                          peak_swap_mib=max((r[2] for r in host), default=None),
                          end_swap_mib=host[-1][2] if host else None,
                          peak_detector_rss_mib=max((r[3] for r in host if r[3] is not None), default=None),
                          expected_playable=len(valid), longest_expected_gap_s=longest_gap([r[0] for r in valid],lo,hi),
                          longest_feed_gap_s=longest_gap([t for t in feeding if lo <= t < hi],lo,hi),
                          longest_station_sample_gap_s=longest_gap([r[0] for r in samples],lo,hi),
                          longest_fresh_frame_gap_s=longest_gap(fresh,lo,hi),
                          different_awake_frames=len({f["sha256"] for f in frames if f.get("state")=="awake"}),
                          non_home_samples=sum(r[3]!="home" and not any(a<=r[0]<=b for a,b in recovery_windows(recovery,"home_at"))
                                               for r in samples),
                          steady_feed_gap_s=gap([t for t in feeding if lo<=t<hi],lo,hi,"feed_at"),
                          steady_sample_gap_s=station_gap([r[0] for r in samples],lo,hi),
                          steady_frame_gap_s=gap(fresh,lo,hi,"frame_at"),
                          steady_call_gap_s=gap([r[0] for r in valid],lo,hi,"call_at")))
    boots = sorted({r[1] for r in screens})
    oom_rises = sum(max(0, int(b[4])-int(a[4])) for a,b in zip(screens,screens[1:]) if a[1]==b[1])
    limits = dict(feed_or_observer_gap_s=25, fresh_frame_gap_s=30, expected_report_gap_s=184)
    failures = list(reboot_failures)
    baseline = plan["ext4_baseline"] if plan else 0
    if (missing_sd or not ext4_counts or max(ext4_counts)>baseline or root_readonly
            or full_integrity!=["ok"] or fk_errors!=0):
        failures.append("SD telemetry, ext4, mount state or SQLite integrity failed")
    for n, hour in enumerate(hours,1):
        if (hour["steady_feed_gap_s"] > 25 or hour["steady_sample_gap_s"] > 25
                or hour["steady_frame_gap_s"] > 30 or hour["steady_call_gap_s"] > 184
                or hour["different_awake_frames"] < 2 or hour["missing_expected_species"] or not hour["expected_playable"]
                or hour["detections"] != hour["readable"] or (hour["non_home_samples"] and not allow_network_changes)):
            failures.append(f"Hour {n} outside acceptance limits")
    restart_changes = {f"{boot}/{unit}": high-low for (boot,unit),(low,high) in restarts.items() if high!=low}
    if missing_service_samples or restart_changes or incidents:
        failures.append("Service restart, logged incident, or missing unit telemetry")
    report_times = [r[0] for r in linked if start <= r[0] < end and r[2] and r[1] in expected]
    unexpected_species = Counter(r[1] for r in linked if start <= r[0] < end and r[1] not in expected)
    fresh_times = [r[0] for r in screens if r[2].get("state") in ("awake","asleep") and 0 <= r[2].get("age_s",99) <= 10]
    if gap(report_times,start,end,"call_at") > 184 or gap(fresh_times,start,end,"frame_at") > 30:
        failures.append("Detection or virtual display gap across measured window")
    if (not plan and len(boots)!=1) or oom_rises or integrity!=["ok"] or read_errors:
        failures.append("Boot continuity, memory, database, or telemetry check failed")
    if any(r[5] != "throttled=0x0" for r in screens):
        failures.append("Review firmware throttling or missing readings")
    sample_gap = longest_gap([r[0] for r in screens],start,end)
    feed_gap = longest_gap(feeding,start,end)
    if station_gap([r[0] for r in screens],start,end) > 25:
        failures.append("Station telemetry has a gap across the measured window")
    if len(feeding) < 2 or gap(feeding,start,end,"feed_at") > 25:
        failures.append("Audio feed stalled or evidence missing across measured window")
    try:
        fixture_passed = json.loads((state/"live-summary.json").read_text()).get("passed") is True
    except (OSError, ValueError, AttributeError):
        fixture_passed = False
    if not obs.is_file() or not fixture_passed:
        failures.append("Final detector/clip validation did not pass")
    return dict(start_utc=utc(start),end_utc=utc(end),duration_s=end-start,limits=limits,
                reboot_plan=plan, recovery=recovery, sqlite_integrity=full_integrity, foreign_key_errors=fk_errors,
                observed_sd_write_mib=round(sum(h["sd_write_mib"] or 0 for h in hours),2) if disk else None,
                ext4_errors_max=max(ext4_counts,default=None), read_only_samples=root_readonly,
                boot_ids=boots, database=integrity, oom_rises=oom_rises, read_errors=read_errors,
                unexpected_species_counts=dict(sorted(unexpected_species.items())),
                sd_io_errors=sd_errors, allow_network_changes=allow_network_changes,
                service_restart_changes=restart_changes, journal_incidents=incidents,
                longest_station_sample_gap_s=sample_gap, longest_feed_gap_s=feed_gap,
                longest_expected_gap_s=longest_gap(report_times,start,end),
                longest_fresh_frame_gap_s=longest_gap(fresh_times,start,end),
                peak_temperature_c=max((r[6] for r in screens),default=None),
                min_available_mib=min((round(r[7],1) for r in screens),default=None),
                disk_change_mib=screens[0][8]-screens[-1][8] if screens else None,
                hours=hours, station_checks_passed=not failures, failures=failures)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--start",type=int,required=True)
    parser.add_argument("--end",type=int,required=True)
    parser.add_argument("--allow-network-changes", action="store_true",
                        help="Report Wi-Fi mode changes separately from recorder continuity")
    parser.add_argument("--kit",type=Path,default=Path.home()/"birdnet-pi-test")
    parser.add_argument("--save-missing", action="store_true",
                        help="recover a missing report after the recorder has stopped")
    args=parser.parse_args()
    if args.end <= args.start:
        parser.error("end must follow start")
    report = args.out/"overnight-review.json"
    if args.save_missing and report.is_file():
        raise SystemExit(0)
    entries=json.loads((args.kit/"fixtures/manifest.json").read_text())
    expected={r["expected"] for r in entries if r["kind"]=="call"}
    result=summarize(args.out.resolve(),args.start,args.end,expected,args.allow_network_changes)
    if args.save_missing:
        args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
        result["review_source"] = "Post-run review of the available evidence"
        tmp = report.with_suffix(".json.part")
        tmp.write_text(json.dumps(result, indent=2)+"\n")
        tmp.replace(report)
    else:
        print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["station_checks_passed"] else 1)
