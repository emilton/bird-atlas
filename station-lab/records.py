"""CSV tables keyed by run_id and overlap_s. Times use milliseconds."""
import csv

TIMINGS = ("inference", "recent_during_replay", "seek_during_replay")


def metric_rows(series, r):
    host, source, hashes = r["host"], r["source"], r["files_sha256"]
    context = {
        "series": series, "run_id": r["run_id"], "started_utc": r["started_utc"],
        "cpu": host["cpu"], "platform": host["target"], "os_release": host["os_release"],
        "commit": source["commit"], "changes_sha256": source["changes_sha256"],
        "recording_sha256": hashes["recording"], "model_sha256": hashes["model"],
        "labels_sha256": hashes["labels"], "replay_sha256": r["lab_sha256"]["replay_test.go"],
        "go": r["go"], "onnxruntime": r["onnxruntime"], "threads": r["inference_threads"],
        "threshold": r["threshold"], "window_s": r["window_s"], "upstream_checks_passed": len(r["checks"]),
    }
    for p in r["replays"]:
        row = {**context, "overlap_s": p["overlap_s"], "recording_s": p["recording_seconds"],
               "history_rows": p["history_rows"], "windows": p["windows"], "hits": len(p["hits"]),
               "stored_hits": p["stored_replay_hits"], "clip_bytes": p["clip_bytes"]}
        for key in ("classifier_load_ms", "first_recent_ms", "full_clip_ms", "wav_encode_ms", "peak_process_rss_mib"):
            row[key] = p[key]
        for timer in TIMINGS:
            for field in ("n", "p50_ms", "p95_ms"):
                row[f"{timer}_{field}"] = p[timer][field]
        yield row


def sample_rows(series, result):
    for p in result["replays"]:
        for name in TIMINGS:
            for index, ms in enumerate(p["samples_ms"][name]):
                offset = index * p["step_samples"] / p["sample_rate_hz"] if name == "inference" else ""
                yield {"series": series, "run_id": result["run_id"], "overlap_s": p["overlap_s"],
                       "metric": name, "sample_index": index, "audio_start_s": offset, "duration_ms": ms}


def write_csvs(directory, runs):
    for name, rows in (("metrics.csv", metric_rows), ("samples.csv", sample_rows)):
        with (directory / name).open("w", newline="") as fp:
            writer = None
            for series, run in runs:
                for row in rows(series, run):
                    if writer is None:
                        writer = csv.DictWriter(fp, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
