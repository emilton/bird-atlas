"""Run the annotated hour through the Pi's classifier and measure matched live trials."""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if result.returncode:
        return "unavailable: " + result.stderr.strip()
    return result.stdout.strip()


def health():
    services = ["ssh", "birdnet-usb", "birdnet-serial-ssh", "systemd-journald", "NetworkManager", "avahi-daemon"]
    return {"at_epoch": time.time(), "failed_units": command("systemctl","--failed","--plain","--no-legend"),
            "throttled": command("vcgencmd", "get_throttled"),
            "services": {s: command("systemctl", "show", s, "-p", "ActiveState", "-p", "NRestarts") for s in services}}


def sample(phase, pid):
    with open("/proc/stat") as stream:
        ticks = list(map(int, stream.readline().split()[1:9]))
    with open("/proc/meminfo") as stream:
        mem = {line.split(":")[0]: int(line.split()[1]) for line in stream}
    with open("/proc/vmstat") as stream:
        vm = dict(line.split() for line in stream)
    psi_file = Path("/proc/pressure/memory")
    psi = psi_file.read_text().splitlines() if psi_file.exists() else []
    rss = ""
    if pid:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    rss = round(int(line.split()[1])/1024, 2)
        except FileNotFoundError:
            pass
    return dict(elapsed_s=round(time.monotonic()-START,2), phase=phase,
                total_ticks=sum(ticks), busy_ticks=sum(ticks)-ticks[3]-ticks[4],
                available_mib=round(mem["MemAvailable"]/1024,2),
                swap_mib=round((mem["SwapTotal"]-mem["SwapFree"])/1024,2), rss_mib=rss,
                swap_in_pages=vm["pswpin"], swap_out_pages=vm["pswpout"], oom_kills=vm["oom_kill"],
                mem_stall_us=psi[1].split("total=")[1] if len(psi)>1 else "", temp_c=int(Path("/sys/class/thermal/thermal_zone0/temp").read_text())/1000,
                sd_sectors_written=Path("/sys/class/block/mmcblk0/stat").read_text().split()[6],
                free_mib=shutil.disk_usage("/").free//2**20)


def monitor(work, state, stop):
    with (work/"telemetry.csv").open("x",newline="") as f:
        writer = None
        while True:
            row = sample(*state[:])
            if writer is None:
                writer = csv.DictWriter(f,fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            if stop.wait(5):
                break


def run(args):
    from station import digest, environment, read_json, save
    import live
    work = args.out
    work.mkdir(exist_ok=False)
    corpus = args.corpus.resolve()
    info = read_json(corpus/"manifest.json")
    clips = info["clips"]
    assert len(clips)==60 and len({c["file"] for c in clips})==60
    for c in clips:
        if digest(corpus/c["file"]) != c["sha256"]:
            raise RuntimeError(f"Audio checksum mismatch for {c['file']}")
    limiter = None
    if args.thermal_target is not None:
        from thermal_limit import ThermalLimit
        limiter = ThermalLimit(args.thermal_target, work)
        limiter.start()
    prefix = limiter.prefix() if limiter else []
    start_health = health()
    save(work/"start-health.json",start_health)
    save(work/"run.json",dict(corpus_sha256=digest(corpus/"manifest.json"),engine_sha256=digest(args.engine),window_s=3,threads=3,
        threshold=0.70, species_thresholds={}, thermal_target_c=args.thermal_target, profiles=[0,.75,1.5],boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        model_sha256=digest(args.kit/"internal/classifier/data/BirdNET_INT8_ARM.onnx"),build=read_json(args.kit/"build.json")))
    state = ["startup", None]
    sample("preflight", None)
    stop = threading.Event()
    sampler=threading.Thread(target=monitor,args=(work,state,stop),daemon=True)
    sampler.start()
    # Include three distinct sessions and enough labeled activity for each live trial.
    selected = [next(c for c in clips if c["source_file"]==source and c["expected_species"] and not c["unknown_labels_present"])
                for source in sorted({c["source_file"] for c in clips})]
    feed=[dict(c,kind="call",expected=c["expected_species"][0],file=str(corpus/c["file"])) for c in selected]
    save(work/"live-playlist.json",selected)
    original_config = live.config
    try:
        for overlap in (.75,1.5,0.0):
            label = f"{overlap:g}"
            stage=work/("replay-"+label)
            stage.mkdir()
            env=environment(stage)
            env.update(STATION_CORPUS=str(corpus),STATION_OVERLAP=label,STATION_METRICS=str(stage/"predictions.jsonl"))
            print("Starting", stage.name,flush=True)
            if limiter:
                limiter.phase = stage.name
            with (stage/"engine.log").open("w") as log:
                with subprocess.Popen([*prefix,args.engine,"-test.v","-test.run=^TestStationHour$","-test.timeout=3h"],
                                      env=env,cwd=stage,stdout=log,stderr=subprocess.STDOUT) as proc:
                    state[:]=[stage.name,proc.pid]
                    if proc.wait():
                        raise RuntimeError("Classifier stopped in "+stage.name)
            if len((stage/"predictions.jsonl").read_text().splitlines())!=60:
                raise RuntimeError("Incomplete classifier results")
        for overlap in (0.0,1.5,.75):
            stage=work/("live-"+f"{overlap:g}")
            stage.mkdir()
            def config(*args, **kwargs):
                result=original_config(*args, **kwargs)
                result["birdnet"]["overlap"]=overlap
                return result
            live.config=config
            state[:]=[stage.name,None]
            print("Starting",stage.name,flush=True)
            if limiter:
                limiter.phase = stage.name
            options = SimpleNamespace(seconds=245,threads=3,overlap=overlap,threshold=0.70,species_thresholds={},pause_at=None,pause_for=None,daemon_prefix=prefix)
            ok=live.run_live(options,stage,feed)
            result=read_json(stage/"live-summary.json")
            if not result["reached_duration"] or result["exit_code"] != 0 or result["low_disk_space"]:
                raise RuntimeError("Live daemon did not complete "+stage.name)
            if not ok:
                print("Check recognition/clip verdict for",stage.name,flush=True)
    finally:
        stop.set()
        sampler.join()
        if limiter:
            limiter.close()
        end=health()
        save(work/"end-health.json",end)
        bounds=["--since=@"+str(int(start_health["at_epoch"])),"--until=@"+str(int(end["at_epoch"])+1)]
        logs=command("journalctl","--no-pager","-q","-o","json","-p","err",*bounds)
        (work/"service-errors.jsonl").write_text(logs+"\n" if logs else "")
        kernel=command("journalctl","--no-pager","-q","-k","-o","cat",*bounds)
        keywords=("out of memory","oom-kill","under-voltage","undervoltage","mmcblk","i/o error","thermal thrott")
        (work/"kernel-events.txt").write_text("\n".join(l for l in kernel.splitlines() if any(k in l.lower() for k in keywords)))
    (work/"complete").write_text("complete\n")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("kit","engine","corpus","out"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--thermal-target",type=float,help="target SoC temperature in °C for a delegated systemd unit")
    args=parser.parse_args()
    sys.path.insert(0,str(args.kit.resolve()))
    START=time.monotonic()
    run(args)
