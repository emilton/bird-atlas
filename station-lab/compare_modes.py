"""Compare identical resource statistics and bird inventories on shared source audio."""
import argparse
import base64
from bisect import bisect_right
from datetime import datetime
import json
from pathlib import Path
from statistics import median
import wave

from summarize_hour import export, load_csv, phase_source

RESOURCE_TIMES = list(range(90, 241, 5))
RATE = 48000


def interpolate(times, values, point):
    if not times[0] <= point <= times[-1]:
        raise ValueError("The complete measurement interval has not been observed.")
    i = min(max(bisect_right(times, point) - 1, 0), len(times) - 2)
    fraction = (point - times[i]) / (times[i+1] - times[i])
    return values[i] + fraction * (values[i+1] - values[i])


def resource_stats(mode, folder, system):
    # The first phase-tagged whole-board sample is our common time origin.
    rss_key = "rss_mib"
    worker = system
    if mode == "live":
        worker = load_csv(folder/"host.csv")
        rss_key = "daemon_rss_mib"
    times = [float(r["elapsed_s"]) - float(system[0]["elapsed_s"]) for r in system]
    def at(key, t):
        return interpolate(times, [float(r[key]) for r in system], t)
    series = lambda key: [at(key, t) for t in RESOURCE_TIMES]
    rss = [r for r in worker if r[rss_key]]
    # Each process sampler establishes its own zero at the first valid sample.
    wt = [float(r["elapsed_s"]) - float(rss[0]["elapsed_s"]) for r in rss]
    ws = [float(r[rss_key]) for r in rss]
    if min(times[-1], wt[-1]) < RESOURCE_TIMES[-1]:
        return None
    cpu = 100 * (at("busy_ticks", 240)-at("busy_ticks", 90))/(at("total_ticks", 240)-at("total_ticks", 90))
    temps = series("temp_c")
    actual_temps = [float(r["temp_c"]) for t,r in zip(times, system) if 90 <= t <= 240]
    return dict(board_cpu_mean_pct=round(cpu,1), available_ram_median_mib=round(median(series("available_mib")),1),
                worker_rss_median_mib=round(median(interpolate(wt,ws,t) for t in RESOURCE_TIMES),1),
                soc_median_c=round(median(temps),1),soc_peak_c=round(max([temps[0],temps[-1],*actual_temps]),1),
                zram_used_median_mib=round(median(series("swap_mib")),1),interval_start_s=90,
                interval_end_s=240,summary_grid_seconds=5)


def resource_rows(folder, recovery):
    samples = load_csv(folder/"telemetry.csv",allow_interrupted_tail=bool(recovery))
    result=[]
    for overlap in ("0","0.75","1.5"):
        for mode in ("replay","live"):
            label=mode+"-"+overlap
            owner=phase_source(folder,recovery,label)
            phase=owner/label
            source=samples if owner==folder else load_csv(owner/"telemetry.csv")
            selected=[r for r in source if r["phase"]==label]
            if not selected or not phase.exists() or (mode=="live" and not (phase/"host.csv").exists()):
                continue
            stats=resource_stats(mode,phase,selected)
            if stats:
                result.append(dict(overlap_s=float(overlap),mode=mode,**stats))
    return result


def aligned_clips(anchors, phase, audio):
    n=len(audio)//2
    host=load_csv(phase/"host.csv")
    first=next(r for r in host if int(r["feed_connections"])>0)
    # A coarse clock estimate only selects the loop iteration. Source alignment
    # within that iteration comes from exact sample matches at three points.
    origin=datetime.fromisoformat(first["utc"]).timestamp()-int(first["feed_pcm_bytes"])/(2*RATE)
    live=json.loads((phase/"live-summary.json").read_text())
    steady = next((r for r in host if int(r["feed_connections"])==2),None)
    if (live["feed_connections"]!=2 or steady is None
            or int(steady["feed_pcm_bytes"])/(2*RATE)>=45 or live["feed_pcm_bytes"]/(2*RATE)<180):
        raise ValueError("The shared minute interval needs a complete first cycle.")
    obs=load_csv(phase/"observations.csv")
    if {r["id"] for r in obs}!={item[2] for item in anchors}:
        raise ValueError("Missing audio evidence in "+str(phase))
    by_id={r["id"]:r for r in obs}
    out=[]
    for _,_,idx,at,species,points in anchors:
        offsets=set()
        for t,encoded in points:
            part=base64.b64decode(encoded)
            start=audio.find(part)
            if start<0 or start%2 or audio.find(part,start+1)>=0:
                raise ValueError("Nonunique or missing WAV alignment")
            offsets.add((start//2-t*RATE)%n)
        if len(offsets)!=1 or len(points)<2:
            raise ValueError("Expected matching fingerprints from distinct parts of the clip.")
        start=offsets.pop()/RATE
        start+=round((int(at)-origin-start)/(n/RATE))*(n/RATE)
        duration=float(by_id[idx]["clip_seconds"])
        if abs(int(at)-origin-start)>40:
            raise ValueError("Ambiguous playback loop")
        out.append((start,start+duration,species))
    return out


def inventory(intervals, birds, clips):
    # Compare the two complete interior minutes. The initial FFmpeg probe
    # precedes these minutes, and neither minute is repeated.
    expected={(i,s) for i in (1,2) for s in clips[i]["expected_species"]}
    middle=set(); certain=set(); possible=set()
    for begin,end,species in intervals:
        if species.split()[0].lower() not in birds: continue
        for i in (1,2):
            a,b=i*60,(i+1)*60
            if a<=(begin+end)/2<b:middle.add((i,species))
            if a<=begin and end<=b:certain.add((i,species))
            if begin<b and end>a:possible.add((i,species))
    return dict(shared_audio_s=120,known_bird_species_minutes=len(expected),matched_bird_species_minutes=len(middle&expected),
                extra_bird_species_minutes=len(middle-expected),unique_bird_labels=len({s for _,s in middle}),
                boundary_sensitive_species_minutes=len(possible-certain),
                matched_min_if_boundary_ambiguous=len(certain&expected),matched_max_if_boundary_ambiguous=len(possible&expected))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("corpus","results","taxonomy","anchors"): p.add_argument(key,type=Path)
    p.add_argument("--recovery",type=Path)
    p.add_argument("--remote-name",required=True)
    p.add_argument("--recovery-name",default="live-recovery-02")
    a=p.parse_args()
    export(a.results/"matched-resource-statistics.csv",resource_rows(a.results,a.recovery))
    clips=json.loads((a.results/"live-playlist.json").read_text())
    samples=[]
    for c in clips:
        with wave.open(str(a.corpus/c["file"])) as f:samples.append(f.readframes(f.getnframes()))
    data=b"".join(samples)
    genera=json.loads(a.taxonomy.read_text())["genera"]
    birds={g for g,v in genera.items() if v["class"]=="Aves"}
    anchors=[json.loads(line) for line in a.anchors.open()]
    result=[]
    alignment=[]
    for o in ("0","0.75","1.5"):
        replay=phase_source(a.results,a.recovery,"replay-"+o)/("replay-"+o)/"predictions.jsonl"
        if replay.is_file():
            wanted={c["id"]:i for i,c in enumerate(clips)}
            part={r["id"]:r for r in (json.loads(l) for l in replay.open() if l.endswith("\n")) if r["id"] in wanted}
            if set(part)==set(wanted):
                intervals=[(wanted[k]*60+h["start_s"],wanted[k]*60+h["start_s"]+3,h["species"]) for k,r in part.items() for h in r["hits"]]
                result.append(dict(overlap_s=float(o),mode="replay",**inventory(intervals,birds,clips)))
        label="live-"+o; phase=a.results/label; name=a.remote_name
        if a.recovery and (a.recovery/label/"live-summary.json").exists():
            phase=a.recovery/label;name=a.recovery_name
        if (phase/"live-summary.json").exists():
            selected=[r for r in anchors if r[0]==name and r[1]==label]
            mapped=aligned_clips(selected,phase,data)
            for source,(start,end,species) in zip(selected,mapped):
                alignment.append(dict(overlap_s=float(o),observation_id=source[2],species=species,
                                      source_start_s=round(start,6),source_end_s=round(end,6),
                                      verified_audio_anchors=len(source[5])))
            result.append(dict(overlap_s=float(o),mode="live",**inventory(mapped,birds,clips)))
    export(a.results/"matched-bird-inventory.csv",result)
    export(a.results/"live-clip-source-times.csv",alignment)


if __name__=="__main__":
    main()
