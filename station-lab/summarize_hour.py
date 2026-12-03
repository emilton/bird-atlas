"""Score the annotated-hour runs and the corresponding paced live measurements."""
import argparse
from collections import defaultdict
import csv
import io
import json
import math
from pathlib import Path
from statistics import median


def load_csv(path, *, allow_interrupted_tail=False):
    if allow_interrupted_tail:
        # An abrupt loss of power can leave an allocated, unwritten final block.
        # Only score complete rows. Keep the original file for inspection.
        raw = path.read_bytes().rstrip(b"\x00")
        if b"\x00" in raw:
            raise ValueError("Unexpected internal gap in "+str(path))
        raw = raw[:raw.rfind(b"\n")+1]
        return list(csv.DictReader(io.StringIO(raw.decode())))
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def export(path, rows):
    if not rows:
        return
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def phase_source(original, recovery, phase):
    """Keep each phase on a single boot when an interrupted trial was repeated."""
    return recovery if recovery and (recovery/phase).is_dir() else original


# The Cornell annotators labeled birds. These two frog labels are present in the
# bundled BirdNET v2.4 vocabulary and cannot be graded against bird annotations.
FROG_LABELS = {"Lithobates clamitans", "Lithobates catesbeianus"}


def score(folder, clips):
    records = [json.loads(line) for line in (folder/"predictions.jsonl").read_text().splitlines()]
    names = [r["id"] for r in records]
    if len(names) != len(set(names)) or set(names) != set(clips):
        raise ValueError("Every setting must have exactly one result per minute.")
    rows = []
    timing = []
    model_seen = set()
    found = set()
    for result in records:
        clip=clips[result["id"]]
        expected=set(clip["expected_species"])
        observed={h["species"] for h in result["hits"]}
        found |= expected & observed
        model_seen |= observed
        timing.extend(result["inference_ms"])
        known=[a for a in clip["annotations"] if a.get("species")]
        matched_events=sum(any(h["species"]==a["species"] and h["start_s"]<a["end_s"] and h["start_s"]+3>a["start_s"]
                            for h in result["hits"]) for a in known)
        rows.append(dict(overlap_s=result["overlap_s"],id=clip["id"],
                         uncertain=clip["unknown_labels_present"],expected=len(expected),
                         matched=len(expected & observed),extra=len(observed-expected),
                         frog_labels=len(observed & FROG_LABELS),
                         missed_species=" | ".join(sorted(expected-observed)),extra_species=" | ".join(sorted(observed-expected)),
                         labeled_events=len(known),events_with_matching_window=matched_events))
    certain=[r for r in rows if not r["uncertain"]]
    tp=sum(r["matched"] for r in certain)
    extra=sum(r["extra"] for r in certain)
    frogs=sum(r["frog_labels"] for r in certain)
    timing.sort()
    return rows,dict(overlap_s=records[0]["overlap_s"],minutes=len(rows),windows=len(timing),
                     expected_species_minutes=sum(r["expected"] for r in rows),matched_species_minutes=sum(r["matched"] for r in rows),
                     matched_unique_species=len(found),unmatched_clear_species_minutes=extra,
                     unmatched_uncertain_species_minutes=sum(r["extra"] for r in rows if r["uncertain"]),
                     clear_frog_species_minutes=frogs, clear_other_unmatched_species_minutes=extra-frogs,
                     clear_bird_label_agreement=round(tp/(tp+extra-frogs),3) if tp+extra-frogs else "",
                     unique_predictions=len(model_seen),
                     matched_annotated_events=sum(r["events_with_matching_window"] for r in rows),
                     annotated_events=sum(r["labeled_events"] for r in rows),
                     inference_p95_s=round(timing[math.ceil(.95*len(timing))-1]/1000,3))


def resources(folder, host):
    label=folder.name
    samples=[r for r in host if r["phase"]==label]
    live=load_csv(folder/"host.csv")
    # Match time using elapsed offsets relative to each trial. Discard startup and shutdown.
    end=float(live[-1]["elapsed_s"])
    began=float(samples[0]["elapsed_s"])
    ss=[r for r in samples if 90 <= float(r["elapsed_s"])-began <= end-5]
    ll=[r for r in live if 90 <= float(r["elapsed_s"]) <= end-5]
    if len(ss)<20 or len(ll)<20 or not all(int(r["feed_pcm_bytes"])>0 for r in ll):
        raise ValueError("Missing steady-state telemetry in "+label)
    def delta(series,key):
        return float(series[-1][key])-float(series[0][key])
    stats=json.loads((folder/"live-summary.json").read_text())
    return dict(whole_pi_cpu_pct=round(100*delta(ss,"busy_ticks")/delta(ss,"total_ticks"),1),
                birdnet_cpu_pct_of_four_cores=round(25*delta(ll,"daemon_cpu_seconds")/delta(ll,"elapsed_s"),1),
                available_median_mib=round(median(float(r["available_mib"]) for r in ss),1),
                available_min_mib=round(min(float(r["available_mib"]) for r in ss),1),
                daemon_median_rss_mib=round(median(float(r["daemon_rss_mib"]) for r in ll),1),
                swap_median_mib=round(median(float(r["swap_mib"]) for r in ss),1),
                phase_peak_temp_c=max(float(r["temp_c"]) for r in samples),
                live_steady_median_temp_c=round(median(float(r["temp_c"]) for r in ss),1),
                live_steady_peak_temp_c=max(float(r["temp_c"]) for r in ss),
                live_min_available_including_startup_mib=min(float(r["available_mib"]) for r in samples),
                sd_written_mib=round(delta(ss,"sd_sectors_written")/2048,2),
                relayed_audio_s=round(stats["feed_pcm_bytes"]/96000,1),
                feed_connections=stats["feed_connections"], live_detections=stats["detections"],valid_wav_clips=stats["valid_linked_clips"],
                reached_duration=stats["reached_duration"],exit_code=stats["exit_code"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus",type=Path)
    parser.add_argument("results",type=Path)
    parser.add_argument("--recovery","--live-recovery",dest="recovery",type=Path,
                        help="a completed repeat of interrupted phases on a new boot")
    args=parser.parse_args()
    clips={c["id"]:c for c in json.loads((args.corpus/"manifest.json").read_text())["clips"]}
    recovery = args.recovery
    hosts={args.results:load_csv(args.results/"telemetry.csv", allow_interrupted_tail=bool(recovery))}
    if recovery:
        if not (recovery/"complete").exists():
            raise ValueError("The recovery run has not finished.")
        original=json.loads((args.results/"run.json").read_text())
        repeated=json.loads((recovery/"run.json").read_text())
        for key in ("corpus_sha256","model_sha256","engine_sha256","threads","threshold","window_s","thermal_target_c"):
            if original.get(key)!=repeated.get(key):
                raise ValueError("Mismatched recovery configuration: "+key)
        hosts[recovery]=load_csv(recovery/"telemetry.csv")
    all_rows, summary=[],[]
    for overlap in (0,.75,1.5):
        label=f"{overlap:g}"
        replay_name="replay-"+label
        live_name="live-"+label
        replay_source=phase_source(args.results,recovery,replay_name)
        live_source=phase_source(args.results,recovery,live_name)
        rows,row=score(replay_source/replay_name,clips)
        rows_replay = [r for r in hosts[replay_source] if r["phase"]==replay_name and r["rss_mib"]]
        row.update(replay_sample_span_s=round(float(rows_replay[-1]["elapsed_s"])-float(rows_replay[0]["elapsed_s"]),1),
                   replay_peak_temp_c=max(float(r["temp_c"]) for r in rows_replay),
                   replay_peak_rss_mib=max(float(r["rss_mib"]) for r in rows_replay))
        row.update(resources(live_source/live_name,hosts[live_source]))
        row["replay_boot_id"]=json.loads((replay_source/"run.json").read_text())["boot_id"]
        row["live_boot_id"]=json.loads((live_source/"run.json").read_text())["boot_id"]
        control = args.results/"thermal-control.csv"
        if control.exists():
            for mode in ("live", "replay"):
                source=live_source if mode=="live" else replay_source
                controlled=load_csv(source/"thermal-control.csv",allow_interrupted_tail=bool(recovery) and source==args.results)
                active = [r for r in controlled if r["phase"]==mode+"-"+label and int(r["processes_in_quota_group"])>0]
                if not active:
                    raise ValueError("No detector processes measured in temperature-controlled "+mode+"-"+label)
                temps = sorted(float(r["soc_temp_c"]) for r in active)
                row[mode+"_control_peak_c"] = max(temps)
                row[mode+"_control_p95_c"] = temps[math.ceil(.95*len(temps))-1]
                row[mode+"_control_pct_at_or_below_61"] = round(100*sum(v<=61 for v in temps)/len(temps),1)
                row[mode+"_quota_median_pct_one_core"] = median(int(r["cpu_quota_pct_one_core"]) for r in active)
        all_rows.extend(rows)
        summary.append(row)
    export(args.results/"per-minute-comparison.csv",all_rows)
    by_clip = defaultdict(list)
    for row in all_rows:
        by_clip[row["id"]].append(row)
    choices = []
    for clip_id, variants in by_clip.items():
        def rank(v):
            # Prefer observing more of this minute's labeled species. Unknown
            # calls make extra labels ambiguous, so do not penalize them here.
            return (-v["matched"], 0 if v["uncertain"] else v["extra"]-v["frog_labels"], v["overlap_s"])
        best = min(variants, key=rank)
        choices.append(dict(id=clip_id, retrospective_overlap_s=best["overlap_s"],
                            annotated_species=best["expected"], matched=best["matched"],
                            unmatched=best["extra"], unidentified_sound=best["uncertain"]))
    export(args.results/"per-minute-best.csv", choices)
    export(args.results/"comparison.csv",summary)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    main()
