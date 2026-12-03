# BirdNET-Go station lab

Use this lab to check whether a code or settings change preserves bird detections, clip playback and recovery behavior. It builds the adjacent BirdNET-Go checkout, including uncommitted edits. Each replay runs in a new process against a disposable SQLite database and clip directory. The host needs no microphone, plug, Wi-Fi configuration or running BirdNET-Go service.

Use the [Wi-Fi and recorder reliability plan](RELIABILITY.md) for ten-minute fault rounds, per-round log review and the overnight acceptance test.

## Install on the test Pi

Use the [microphone-free Pi kit](pi-kit/README.md) for a 64-bit Pi OS Lite station. The [ARM64 archive](../output/birdnet-go-pi-test-arm64.tar.gz) includes the daemon, fixed recordings, replay and maintenance tests.

### Rebuild the installation kit on the prepared Mac

Run the following from the project root after changing the backend. The build uses the lab's Go SDK, Zig 0.14.1 as the ARM64 Linux C cross-compiler, the pinned Linux ONNX runtime and the existing licensed source recordings under `field-guide/media/audio`. The Pi receives prebuilt files. The package build reads the sources at the revision and local-changes digest recorded in `build.json`. A Go overlay binds the test API to loopback. The inference model and labels ship alongside the binary.

```sh
python3 station-lab/pi-kit/build_native.py --offline --target linux-arm64 --dest station-lab/.cache/pi-build/linux-arm64 --zig station-lab/.cache/pi-build/cross/ziglang/zig
python3 station-lab/pi-kit/stage.py --target linux-arm64 --dest station-lab/.cache/pi-build/next/birdnet-pi-test --ffmpeg ffmpeg
tar -czf birdnet-go-pi-test-arm64.tar.gz -C station-lab/.cache/pi-build/next birdnet-pi-test
shasum -a 256 birdnet-go-pi-test-arm64.tar.gz > birdnet-go-pi-test-arm64.tar.gz.sha256
```

Use a fresh staging directory for each package. Supply the path to an FFmpeg executable if it is absent from PATH. If rebuilding the cross environment from scratch on Apple silicon, run `station-lab/bootstrap.sh`, install the `ziglang==0.14.1` Python package with `--target station-lab/.cache/pi-build/cross`, and run `sh birdnet-go/scripts/fetch-onnxruntime.sh install 1.32.0 linux-arm64 station-lab/.cache/linux-arm64/ort-1.32.0`. Keep the downloaded NuGet archive alongside the runtime to supply the license files. Omit `--offline` for the first build to fetch pinned Go modules. For the workstation verification build, switch both target arguments to `darwin-arm64`, choose separate output directories and omit `--zig`.

## Run on this Mac

The tools are already prepared in this workspace. Run these commands from the project directory.

```sh
cd station-lab
./lab.py run
```

The last line is the path to the new `result.json`. To compare against the saved three-thread baseline, replace the path in the second command with the one the first command printed.

```sh
./lab.py run --threads 2
./lab.py compare baseline-macos-arm64.json results/YOUR-RUN/result.json
```

For a code change, edit the sibling `birdnet-go` checkout and run `./lab.py run` again with the same settings. To test another worktree, use `./lab.py --repo /path/to/birdnet-go run`. A Go build overlay supplies the replay test without writing it into upstream. Results record the commit, a digest of local changes, hardware, runtime versions, file hashes and the applied settings. The comparison lists added and missing species windows and shows p95 inference, list and seek times alongside peak process memory.

Use these commands to vary one input or reuse the build.

```sh
./lab.py run --overlap 1.5 --threads 3
./lab.py run --prepared --fixture /path/to/local-dawn-excerpt.wav
./lab.py run --prepared --watchdog-script /path/to/candidate-watchdog.js
```

Use a short, uncompressed mono 48 kHz 16-bit PCM WAV of at least 15 seconds. The replay loads it into memory. Use several independently labelled excerpts, including quiet intervals, before drawing conclusions about recognition quality. A candidate plug script receives mock HTTP responses and a recording relay. It must support the timer, HTTP and switch calls used by the companion script.

## Graphs and recorded measurements

[Benchmark overview](benchmarks/macos-arm64/benchmark.png) · [Per-window timeline](benchmarks/macos-arm64/timeline.png) · [Vector chart](benchmarks/macos-arm64/benchmark.svg) · [Summary CSV](benchmarks/macos-arm64/metrics.csv) · [Individual timing samples](benchmarks/macos-arm64/samples.csv)

The initial benchmark contains ten independent runs on this Mac. Five used three threads and five used two. Each run replayed both overlaps. The overview shows one point per replay and a line at the median of the five repeats. The timeline shows when inference slowed during the recording and where the classifier found a bird. Both thread counts produced exactly the same hit windows in every repeat. At 1.5 s overlap the median of the five per-run p95s was 18.66 ms with three threads and 23.80 ms with two. The spread across runs is visible in the chart.

Every new run writes three files alongside its logs.

| File | Contents |
| --- | --- |
| `result.json` | Full configuration and hashes, per-hit species, score and time, individual timing samples, checks and watchdog decisions. |
| `metrics.csv` | One row per run and overlap, with host, revision, settings, sample counts, p50/p95 inference and handler durations, peak process RSS, startup, first list, WAV write, full clip, and hit counts. |
| `samples.csv` | One row per timed operation. Join on `run_id` and `overlap_s`. The `sample_index` counts from zero within a metric. Inference rows also record the audio window start in seconds. Durations are in milliseconds. |

To collect another five repeats per thread count and generate the same graphs, choose a **new output directory**. The runner warms up once, alternates the order of thread counts and overlaps between repeats, then keeps the JSON for every measured run beside the graphs. The plotting wrapper installs Matplotlib in a project-local Python environment on its first use. Python 3.9–3.12 is suitable for the pinned plotting version.

```sh
./benchmark.py --out benchmarks/after-my-change
```

To compare three-thread runs before and after a code change, run this command.

```sh
./plot.sh --out results/change-comparison \
  --series "Baseline" benchmarks/macos-arm64/3-threads \
  --series "Candidate" benchmarks/after-my-change/3-threads
```

The plotter accepts individual result files or directories of results and checks that each series has one source and configuration. Use a separate output directory and figure for each host and recording. An individual `./lab.py run` produces both CSVs even on a Pi without plotting libraries. Copy the JSON back to the workstation to draw its graphs.

## What runs

| Workload | Checks and measurements |
| --- | --- |
| Recognition | The real BirdNET-Go classifier loads the bundled INT8 ARM ONNX model and English labels. It replays three-second windows as fast as the host allows. The default tests 1.5 and 0 seconds of overlap, three inference threads and a 0.70 top-result threshold. Each hit retains its timestamp, scientific name and score. |
| Detection to playable clip | Seed the real v2 SQLite schema with 10,000 synthetic historical entries sharing one clip. For each above-threshold result, export a 15-second WAV and save a detection through the repository. Verify the row count, locate the newest replay clip in the recent list, then seek its bytes by detection ID. |
| Responsiveness under inference | One simultaneous reader repeatedly fetches the latest 20 detections and a 4 KiB byte range. Check full-file and range responses against the file on disk. Record sample counts, p50/p95 handler times, first list, full WAV, write time, classifier startup and peak test-process RSS. |
| Bird facts | Resolve House Finch to family Fringillidae in the bundled offline taxonomy. Exercise local species dictionary and HTTP cache validation. |
| Reporting and recovery | Fourteen upstream checks cover audio liveness, restart escalation, overload recovery, dropped-result visibility, recognizing an existing database after restart, detection confirmation and ID propagation, WAV handling, pending clips and species data. |
| Webpage outage | Three scenarios run the pinned Shelly script against simulated probes. Seven failures, eight failures, and a success between two failure streaks each produce a record of the requested relay actions. The existing script cuts power for 10 seconds after eight failed probes. A candidate can remove that action and the comparison will show it. |

One hit means one above-threshold classifier window. A call spanning several windows can yield multiple hits. The replay saves these directly so differences are visible. Upstream confirmation and reporting rules have separate regression coverage. The live microphone-to-notification pipeline needs an end-to-end field trial.

## Results and isolation

The baseline on this Apple silicon Mac used upstream commit `2185590c83cb21811d57efcdd1ac11d81acc6244`. The table counts its above-threshold windows by species.

| Overlap | Windows | Black-capped Chickadee | House Finch | Dark-eyed Junco |
| ---: | ---: | ---: | ---: | ---: |
| 1.5 s | 79 | 1 | 2 | 2 |
| 0 s | 40 | 1 | 0 | 1 |

For performance comparisons, keep the machine, fixture and settings fixed except for the variable under test. Repeat each configuration and check the request counts. The handler timer includes a response written into memory. Browser render time, Wi-Fi transfer and time to audible playback require a client. The startup and memory figures include the chosen test workload and reflect that host's OS and file cache.

`prepare` uses the network to fetch the checksum-pinned Go SDK, upstream-pinned ONNX Runtime, Go modules and the pinned companion script. Normal `run` rebuilds with module fetching disabled. The workload itself runs under macOS `sandbox-exec` or Linux `bubblewrap` with external networking disabled and writable files limited to a disposable directory. It calls API handlers in process. No service, port, background process or hardware control is installed.

All generated build files live under `.cache/`. The reusable build cache, SDK, native libraries and compiled tests together occupy about 2.3 GiB on this Mac including the plotting environment. `results/` contains per-run JSON, CSV tables and diagnostic logs. Failed workload checks leave their logs in the run directory. Replays discard the database and audio they generated. Delete `.cache/` when finished to reclaim build space, then run `./lab.py prepare` to recreate it. The saved baseline is independent of both directories.

## Fresh host and Raspberry Pi

The setup targets Apple silicon macOS and 64-bit Arm or x86 Linux. It was exercised here on macOS. A fresh build host needs Python 3.9+, Git, Node.js, a native C toolchain, curl, tar, unzip and a SHA-256 utility. On Linux also install `bubblewrap` and enable its unprivileged sandbox support. Run `./lab.py prepare` once, then `./lab.py run`. Run `prepare` again if a candidate adds uncached Go dependencies.

For a 512 MB Pi, build on a larger **64-bit Arm Linux** machine with a compatible distribution and C runtime. Use the same checkout and lab files on the Pi. From the prepared Linux host, copy these paths under the same relative `station-lab/` layout, preserving executable bits and symlinks.

```text
.cache/checks/                       compiled tests and build manifest
.cache/linux-arm64/ort-<version>/    the complete native runtime directory
.cache/watchdog.js                   pinned plug script
```

On the Pi run `./lab.py run --prepared`. It needs Python, Git, Node.js and working bubblewrap. It verifies the build manifest and executable digests, then skips compilation. To collect five repeats per thread count on the Pi without a compiler or plotting libraries, run `./benchmark.py --prepared --data-only --out benchmarks/pi-zero-2w`. Copy that directory back to the Mac for plotting. The Pi path remains to be validated on a board. Starting this way also gives the Pi its own benchmark baseline.

Qualify the device separately with the 72-hour recording trial, microphone removal and reconnection, a router outage and hotspot fallback, power loss, temperature, SD writes, swap, and a real browser on both networks. The field targets in the [station review](../output/pdf/birdnet-go-raspberry-pi-review.pdf) include p95 clip tap-to-sound within one second and a usable page within two seconds.

### Measure the current Pi before changing its image

Copy `pi_baseline.py` to the Pi and run it over SSH. It reads Linux memory and swap counters every five seconds and records the boot ID, default target and display-manager state. It uses the Python standard library and needs no root access. To send the CSV directly to your workstation, omit `--out` and redirect the SSH command's output locally.

```sh
python3 pi_baseline.py record --label current --seconds 120 --out current.csv
```

Use the first minute for idle listening. In the second minute, open the recent list on the same phone and play the same saved clip. Time tap-to-sound on the phone separately. If the Pi boots a desktop, repeat after switching the same card to console boot and use `--label console --out console.csv`. Keep the build, radio connection and BirdNET settings fixed. If the Pi is already headless, keep the first capture as the baseline and move on to recovery testing.

Copy the CSVs back to the lab. The plotting environment used by the existing benchmark can graph them together, or plot one baseline on its own.

```sh
.cache/plots/bin/python pi_baseline.py plot current.csv console.csv --out pi-memory.png
```

The graph shows available memory and the rate of swap reads and writes. Swap space can stay occupied after memory pressure subsides. Paging that recurs during slow playback is the better reason to investigate memory pressure.
