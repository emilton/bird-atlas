# BirdNET-Go Pi bench · microphone-free installation

Start with Raspberry Pi OS Lite **64-bit** on the Zero 2 W. The kit targets Bookworm's glibc ABI and runs entirely from an ordinary user's directory. It includes the ARM64 backend, replay executable, ONNX Runtime, BirdNET v2.4 models, English labels and recordings. Allow about 1 GiB of free storage for the archive, extraction and short trials. Once FFmpeg and Python are installed, the fixtures play offline over loopback.

For physical microphone input on the Zero 2 W, use the [Codec Zero setup and OLED pin map](codec-zero/README.md). The add-on includes the mixer presets, a capture test and a configuration generator for the kit's BirdNET-Go binary.

## Connect the Pi to Home Assistant

Add **MQTT** under **Settings → Devices & services** in Home Assistant and connect it to your MQTT broker. Leave MQTT discovery enabled with the default prefix `homeassistant`. Use the same broker address on the Pi. [Home Assistant MQTT setup](https://www.home-assistant.io/integrations/mqtt/)

For Home Assistant Container with host networking, the project includes a [Mosquitto installer and pairing guide](../../home-assistant-mqtt/README.md).

From an interactive SSH session on the Pi, run the following with your broker URL and account. The setup tool prompts privately for the broker password. Use `mqtts://` for TLS and add `--ca-file /path/to/ca.pem` for a private certificate authority. A broker on a trusted LAN can also use `tcp://HOST:1883`, which sends MQTT traffic without TLS.

```sh
python3 ~/birdnet-pi-test/codec-zero/mqtt_setup.py --broker mqtts://broker.local:8883 --username birdatlas
sudo systemctl restart bird-atlas-recorder@$(id -un)
```

When the recorder runs, look for **Bird Atlas** under Home Assistant’s MQTT devices. The station publishes connectivity and each audio source publishes last species, scientific name and confidence. For an automation on **every detection**, including successive calls of the same species, use an MQTT message trigger on the base topic printed at setup. The JSON payload includes `CommonName`, `ScientificName` and `Confidence` (0–1). Discovery is retained. Detection messages are live. A station waiting for its capture card starts publishing when its recorder starts.

The station stores the account details in its owner-only MQTT profile and generated recorder config. To disable publishing, run `python3 ~/birdnet-pi-test/codec-zero/mqtt_setup.py --disable` and restart the recorder.

## Phone Wi-Fi setup

On this Pi, scan the private device label to join **BirdAtlas**. Open the phone’s Wi-Fi sign-in prompt or visit `http://birdatlas.local`. The first page is **Station settings**. Select or type your 2.4 GHz network name, enter its personal Wi-Fi password, then select **Join home Wi-Fi**. Reconnect your phone to home Wi-Fi and reopen the same address. If the network details are incorrect, rejoin BirdAtlas with the same QR. On the hotspot, `http://192.168.4.1` also works on phones without local-name support.

To install on another matching Pi, install the station website and peripheral kit first. Copy the [wireless bundle](../../output/bird-atlas-wifi-arm64.tar.gz) and its [checksum](../../output/bird-atlas-wifi-arm64.tar.gz.sha256) to the Pi. Run these commands as the station user. The final argument sets the country if the wireless region has not yet been configured.

```sh
sha256sum -c bird-atlas-wifi-arm64.tar.gz.sha256
tar -mxzf bird-atlas-wifi-arm64.tar.gz
sh bird-atlas-wifi/install.sh US
```

Print that station’s `~/.local/share/bird-atlas-setup/setup.png`. Each Pi generates its own hotspot key and device setup code. The installer keeps both across updates. The HTTP website listens on the local WLAN and through the existing USB tunnel. On a home LAN the Wi-Fi form requires the device code. Home network credentials go directly to the Pi; NetworkManager stores a successful profile in its root-only system connections.

## Install the field peripherals

The [offline peripherals bundle](../../output/bird-atlas-peripherals-arm64.tar.gz) installs the Codec Zero recorder and Adafruit 4567 portrait display together on the kit's Raspberry Pi OS Lite 64-bit Trixie image. It includes the Debian packages and Python wheels for this image. Copy the bundle and its [checksum](../../output/bird-atlas-peripherals-arm64.tar.gz.sha256) to the Pi. From the directory containing both, run as the station account:

```sh
sha256sum -c bird-atlas-peripherals-arm64.tar.gz.sha256
tar -mxzf bird-atlas-peripherals-arm64.tar.gz
sh bird-atlas-peripherals/install.sh
```

Shut down, disconnect power, fit the green SC0366 and the OLED in factory I²C mode, then power up. The recorder selects the Codec Zero by name, applies the microphone mixer preset and reads the saved detector profile at startup. The display uses the same database and WAVs as the atlas. Its listening indicator checks the actual ALSA capture state. An absent board skips its service independently. The field retention timer checks every five minutes. The recorder keeps its generated configuration under `~/.config/bird-atlas/recorder/` on the SD card.

```sh
systemctl status bird-atlas-recorder@"$USER" birdnet-oled@"$USER" bird-atlas-retention@"$USER".timer
journalctl -b -u bird-atlas-recorder@"$USER" -u birdnet-oled@"$USER" -n 40
```

For a manual microphone test, stop `bird-atlas-recorder@$USER` before opening ALSA with the [capture check](codec-zero/README.md#check-the-external-microphone-with-the-oled-running). Restart the service when finished. Check the OLED during live capture, then play a new detection in the station website.

### Graceful shutdown and unattended return

Use `sudo systemctl poweroff` before disconnecting power. For unattended use, connect a UPS that can report low battery locally, supply power until Linux has halted, switch its Pi output off, and restore that output automatically when mains is stable. Configure its low-battery action to request the same OS poweroff. Measure shutdown time under load on the finished station and leave battery reserve beyond that time. Use a single power path to the Pi so a USB data cable cannot keep it partially powered.

On an orderly stop systemd signals BirdNET-Go first, giving it time to close its audio and database workers. After a successful process exit, the service checkpoints SQLite and writes a durable clean-stop marker. After a crash or interrupted shutdown, the next start opens the existing database, lets SQLite recover its journal and checks integrity before starting capture. A damaged database or a missing previously recorded database raises a service error and preserves the files for restoration from a backup. The enabled service reuses the detector profile, Wi-Fi settings and clips after boot. A UPS can only finish audio writes while it is supplying power.

To qualify a UPS, test a short outage that the battery rides through, a long outage that reaches automatic shutdown, and mains returning while shutdown is in progress. For each, check the boot ID, reconnect to the Pi from another device, play a previously saved recording and confirm a new call appears without login. Keep a separate backup of the configuration, a consistent SQLite backup and its referenced clips. [Raspberry Pi storage guidance](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-003610-WP-3-Making%20a%20more%20resilient%20file%20system.pdf) · [SQLite backup](https://sqlite.org/backup.html)

## Recording retention

The kit’s live runner checks recordings every five minutes. It keeps every clip for its first 72 hours and the five highest-confidence available recordings per bird across the station’s history. A new higher-scoring call can displace an older one. Ties favor the more recent detection, then the higher detection ID. A file shared by multiple detections stays available as long as any detection still needs it. Manually locked recordings are also preserved.

Cleanup removes eligible audio files and clears their clip links. The detection rows, timestamps and confidence scores remain in the v2 SQLite database, so lifetime counts and first and last sightings survive expiration. On versions with a separate spectrogram field, existing thumbnail images stay accessible after their audio expires. Only files linked to a sighting are eligible.

An independently running BirdNET-Go station can run the same policy with the following command, using its own v2 database and matching audio export directory. Run it as the recorder’s user. Configure BirdNET-Go’s competing audio retention policy as `none` when using this worker. The worker checks on startup and every five minutes thereafter. Omitting `--watch` runs one sweep.

```sh
python3 retention.py --watch --database /path/to/observations.db --clips /path/to/clips
```

Use `--dry-run` in place of `--watch` to preview the number of eligible clip paths.

## First run on the Pi

Copy `birdnet-go-pi-test-arm64.tar.gz` and its `.sha256` file into the same directory on the Pi. In that directory, run the commands below. Use a new extraction directory if an earlier kit is already there.

```sh
sha256sum -c birdnet-go-pi-test-arm64.tar.gz.sha256
tar -xzf birdnet-go-pi-test-arm64.tar.gz
cd birdnet-pi-test
python3 station.py check
python3 station.py replay --threads 3 --out results/replay-3t
python3 station.py live --threads 3 --seconds 180 --out results/live-3t
```

If Python or FFmpeg is missing, install `python3` and `ffmpeg` with the OS package manager before running the live test. The replay needs Python 3.9+ and the included runtime. The live test also uses the system FFmpeg. `check` verifies the payload, confirms the platform, loads the runtime and reports the boot target and display-manager state. If a detector is already running on the card, use a separate test card or stop it through its normal service command for a comparable measurement.

Commands return zero on success. Each run uses a fresh output directory for its SQLite database, clips, logs and configuration. Omit `--out` for an automatically named directory. The test kit starts under the current user. Boot services, Wi-Fi credentials, power settings and the existing station database require no changes.

## Detector settings

### Offline Bird Atlas website

For an existing installation, use the [upgrade procedure](../../UPGRADING.md#existing-raspberry-pi). It includes the native recorder startup adapter, both USB and WLAN service reloads, preserved data and post-upgrade checks.

Pi packages start in embedded mode by default (`atlas-site/package.py --embedded`). Settings → Station mode saves the resource mode separately from confidence thresholds. Embedded mode uses one local microphone and one detector, disables enhanced playback and live web spectrogram generation. The browser-only Who’s Calling? game remains available and initializes only when opened. The native recorder clears additional audio sources and camera streams from its managed configuration on startup. The home-server setting selects one saved microphone and preserves the other inputs and their histories for full mode.

The [Pi website installer](../../output/bird-atlas-pi.pyz) adds the station Activity dashboard and both regional field guides to the existing private settings service. It includes the species search, photos, range maps, reference audio and credits. Activity reads the station's sightings and shows a waiting state until the recorder database is available. Settings and Status use the Pi's own API. Article pages share one stylesheet and search script, and the server streams the requested audio bytes from the SD card.

On the Pi, start with the ARM64 kit and its enabled settings service (instructions below). Copy the installer and its [checksum](../../output/bird-atlas-pi.pyz.sha256) into a folder on the SD card, such as your home directory. Allow at least 1 GiB free for the current approximately 273 MB installer, 317 MB extracted site and safe activation staging. Recording storage needs additional space. Then run:

```sh
sha256sum -c bird-atlas-pi.pyz.sha256
python3 bird-atlas-pi.pyz
```

Open [Bird Atlas on the connected Pi](http://127.0.0.1:8765/birds/) from the Mac. The existing **Pi Detector Settings.command** launcher brings up the USB SSH tunnel when needed. The atlas also opens at the same loopback address on the Pi itself. The installer stages the site under `~/.local/share/bird-atlas-site/`, switches the active release, restarts the web service, and checks the species index and the live Activity API. A failed activation restores the previous configuration.

Activity refreshes every 15 seconds while open. The species guide, range maps, reference calls and credits are static files. The site reads the BirdNET-Go v2 SQLite database at `~/.local/share/bird-atlas/observations.db` and opens recordings from its sibling `clips/` directory. A new station shows **Waiting for recorder** until its field database exists. Point the field recorder’s SQLite and audio export settings at these locations, or set the web service’s `BIRD_ATLAS_DATABASE` and `BIRD_ATLAS_CLIPS` environment variables to the recorder’s actual paths. Station dates follow the Pi’s system time zone. `BIRD_ATLAS_TIMEZONE` can override it with a name such as `America/Chicago`. Installing the site does not start the recorder or a benchmark.

To regenerate the installer after a site edit, rebuild the field guide, run `python3 -B field-guide/verify.py --archive`, then run `python3 station-lab/pi-kit/atlas-site/package.py` from the project root. All web content is prepared before installation.

The website build defaults to `--embedded`. Full-mode assets remain on disk so the saved setting can restore them without rebuilding; the game initializes only when opened, and embedded mode does not permit enhanced audio processing or live web spectrogram generation. The identification guide, portraits, reference calls and station controls remain available. Pass `--no-embedded` to start another host in full mode. The home-server packager starts in full mode and keeps its installer separate from the Pi installer.

For the production Pi, plan for one microphone and one BirdNET model. Inference threads are workers within that single detector, not additional audio feeds. Keep unrelated DNS services out of the recording workload. Tune thread and Go memory settings from measured inference time, available memory, active swapping and web response time rather than CPU-core count alone.

In embedded mode, the Pi gives an actively used website or setup portal priority over recognition. Page entry and actual interaction renew a per-tab lease for at most 60 seconds; leaving or hiding a page releases that tab. A visible but untouched page expires, and status, activity and notification polling do not renew the lease. USB and WLAN share the leases. The independent `bird-atlas-portal-priority@<user>.service` stops the enabled native recorder cleanly, freeing its model memory, then resumes only the clean stop it owns after the final lease ends. A short grace avoids a restart between linked pages. Audio during the pause is discarded, and model initialization takes time when recording resumes. A recorder already stopped, disabled, failed, or manually running while disabled remains operator-managed.

The website installer updates the root-owned controller transactionally on a Pi with the native recorder installed. It needs noninteractive `sudo` for this step and stops before website activation if that is unavailable. Previous controller files and enabled/active state are recorded under the deployment backup's `native-portal-priority/previous.json`; the website's `previous.json` includes that backup path. To inspect or disable portal priority:

```sh
sudo systemctl status bird-atlas-portal-priority@$(id -un).service
sudo systemctl disable --now bird-atlas-portal-priority@$(id -un).service
```

Disabling the controller relinquishes its own clean pause. A controller restart recovers its root-owned runtime marker; browser/server crashes still expire after 60 seconds, and reboot clears boot-scoped leases. For rollback, restore the previous website using its deployment metadata and run `sudo python3 <release>/portal_priority.py restore --backup <native-portal-priority-backup>` to restore the matching controller files and service state. Recognition and observation files live outside the website releases.

The native Codec Zero service supplies the embedded profile `BIRD_ATLAS_RECORDER_THREADS=2`, `GOMEMLIMIT=64MiB` and `GOGC=50`. Its startup adapter applies the explicit two-worker setting while retaining the saved confidence thresholds and overlap. `GOMEMLIMIT` is a soft target for Go-managed memory: it does not cap total process memory or native inference-library allocations. The December 4 comparison used the same detector/model and preserved accepted fixture predictions and confidence scores, with comparable inference latency. This is a provisional Zero 2 W profile exercised with one paced recorded input; it is not a claim of physical microphone validation or an optimum for every Pi. Manual benchmark defaults and the home/Mac runtime are unchanged.

The site installer reloads both the USB settings service and an installed phone Wi-Fi portal. The portal imports the installed server at startup, so replacing `/opt/bird-atlas-wifi/portal.py` also requires restarting both `bird-atlas-settings.service` and `bird-atlas-wlan@<user>.service`. Verify that USB and WLAN return the current Activity script, guide assets and presence API before removing older releases.

Upgrades retain the current site and one verified previous release for rollback. Restore metadata and configuration snapshots are saved under `~/.local/share/bird-atlas-site/backups/site-before-*/`. Deployment and cleanup share `.home-release.lock`. On Raspberry Pi OS, the following optional command shares identical static site files across those releases. The recorder database, captured clips, and detector settings live outside these directories.

```sh
cd ~/.local/share/bird-atlas-site
hardlink --ignore-time --respect-name --respect-xattrs --method memcmp --cache-size 4M [0-9a-f]???????????????/site
```

In the December 1 Zero 2 W test over USB with Wi-Fi down, the live site occupied 270 MiB on the SD card, or 282 MiB including two rollback releases after sharing identical files. The web process peaked at 24.9 MiB resident memory while testing article search, Settings, Status, the register, and five reference tracks with up to three transfers at once. The field detector was idle during this measurement.

### Enable the settings service

For a fresh installation in `~/birdnet-pi-test`, enable the loopback settings page once on the Pi.

```sh
install -Dm644 bird-atlas-settings.service ~/.config/systemd/user/bird-atlas-settings.service
sudo loginctl enable-linger "$(id -un)"
systemctl --user daemon-reload
systemctl --user enable --now bird-atlas-settings.service
```

On the Mac, open `Pi Detector Settings.command` with the Pi connected over USB. The settings page uses the station’s SSH key and saves a detector profile for subsequent live and replay sessions. The starting baseline uses a fixed three-second window, 0.75 seconds of overlap and 0.60 global confidence. Find a bird by common or scientific name to set an individual cutoff from 0 to 1. Remove its entry to inherit the global value. Settings history on the Pi shows the last 50 saved changes. You can also download a profile from the public Bird Atlas settings panel, copy it onto the Pi and run `python3 detector_settings.py --import-profile bird-atlas-detector.json` from the kit. The stored profile lives at `~/.config/bird-atlas/detector.json`. A one-run override such as `python3 station.py live --overlap 0.75` takes precedence.

The Settings page has confidence sliders and an overlap stepper in 0.05-second increments. The USB-connected Status page shows whole-board CPU usage, CPU temperature, available RAM, storage, uptime, service states and the current workload. It refreshes every 10 seconds while visible and shows the saved settings separately from the current run. Status collection is lazy: a request starts at most one background job per web process, with a 10-second reuse period after collection finishes and no periodic sampling loop. The first response does not wait for process and service checks. Responses include the sample time, age and collection state; the page labels delayed or failed refreshes and shows when the readings were taken. Saved settings are read afresh for each response. The public Status page can read these metrics from the USB-connected Mac’s loopback tunnel. If the browser blocks local requests, use **Open USB-connected status**.

## Annotated field recordings and temperature testing

The hour benchmark takes a folder containing sixty one-minute WAV files and their expert annotations in `manifest.json`. The prepared field corpus comes from [Cornell’s Sapsucker Woods recordings](https://zenodo.org/records/7079380), licensed under CC BY 4.0. Put the audio folder on the Pi, choose a fresh results directory for each run, and run from the installed ARM64 kit:

```sh
python3 hour_benchmark.py --kit "$PWD" --engine "$PWD/bin/replay.test" --corpus "$HOME/pi-hour-soundscapes" --out "$PWD/results/field-hour"
```

The replay scores every complete three-second window at three overlaps (0, 0.75 and 1.5 seconds) using three threads and a 0.70 confidence threshold. Each overlap also has a separate 245-second microphone-speed feed through FFmpeg, the actual server, SQLite and WAV export. The replay stresses the classifier to establish throughput. Use the paced trials for normal monitoring load. The output includes temperature, system CPU, available memory, paging, SD writes, and scoped service and kernel errors.

A temperature-controlled repeat needs a separate delegated user unit. The controller checks the SoC sensor about once a second and adjusts the Linux CPU quota for the detector and its children. The audio source and the controller run outside that quota. The requested temperature is a feedback target and the measured peak can briefly exceed it.

```sh
systemd-run --user --wait --unit=bird-atlas-field-thermal --property=Delegate=cpu /usr/bin/python3 "$PWD/hour_benchmark.py" --kit "$PWD" --engine "$PWD/bin/replay.test" --corpus "$HOME/pi-hour-soundscapes" --out "$PWD/results/field-hour-60c" --thermal-target 60
python3 summarize_hour.py "$HOME/pi-hour-soundscapes" "$PWD/results/field-hour-60c"
```

Keep the SSH session open until the unit finishes. The summary counts a species once per minute and also scores individual annotation boxes against the timestamps of the matching three-second predictions.

## What the station hears

The six labeled recordings play in this order. Each fixture is 22 seconds including its leading and trailing silence. The source attribution, license for each adapted recording, and checksums are in `fixtures/manifest.json`.

| Order | Species | Fixture |
| --- | --- | --- |
| 1 | American Crow | amecro |
| 2 | Great Horned Owl | grhowl |
| 3 | Blue Jay | blujay |
| 4 | Northern Cardinal | norcar |
| 5 | House Finch | houfin |
| 6 | Dark-eyed Junco | daejun |
| 7 | Digital silence | silence |

**Replay** runs one fresh process per fixture, feeds PCM directly into the classifier, seeds 10,000 SQLite records and times recent-list retrieval and 4 KiB clip seeks during inference. It checks the stored hit count, WAV bytes, and an offline species-family lookup. Each known call must produce its labeled species at least once at 0.70 confidence, and silence must produce zero accepted windows. The separate two-minute `soundscape.wav` reproduces the earlier benchmark. Its five reference windows and species must agree with the prior three-thread reference. Overlapping windows can contain the same call. Use these eight recordings for repeatable regression checks. Estimating field accuracy requires independent field recordings.

**Live** loops the six calls and silence at microphone speed through FFmpeg, BirdNET-Go's normal audio ingestion, detection processor, SQLite writer and WAV exporter. It keeps the input and the backend listener on loopback. One full loop lasts 154 seconds. An uncomplicated run passes when the daemon lasts the configured duration, shuts down cleanly, stores an expected species with a readable clip, has a recent expected report within one loop plus 30 seconds, and all stored detections link to readable WAVs. Review the complete species list, including extra species. On a short trial a small scheduling change can move an overlapping detection window.

## Compare two threads and test maintenance

```sh
python3 station.py replay --threads 2 --out results/replay-2t
python3 station.py live --threads 2 --seconds 180 --out results/live-2t
python3 station.py live --threads 3 --seconds 240 --pause-at 75 --pause-for 30 --out results/maintenance
```

The maintenance drill shuts down BirdNET-Go, leaves it stopped for the requested interval, and starts a fresh process on the same database. The fixture clock advances throughout the gap. Birds calling then go unrecorded. The drill additionally requires a playable report before the stop, preservation of its database ID and clip path, and a fresh expected report after restart. `lifecycle.csv` and the phase column in `host.csv` show the actual timing. The pause is driven by this test command. Visitor activity, desktop display power and Wi-Fi mode are outside this build.

| Recommendation from the review | Practical tradeoff and test decision |
| --- | --- |
| Start on Lite, boot to console | A phone or SSH supplies administration. Check available RAM and paging on the 512 MiB board before changing graphics or GPU settings. |
| Start at three inference threads, 1.5 s overlap | Try two threads on the same card, power supply and fixtures. Choose two if it preserves the expected reports, keeps inference below its 1,500 ms stride under load, and improves sustained headroom. Repeat each workload at least three times in alternating order and compare the spread. |
| Give maintenance priority | A clean stop frees the model and worker processes. It creates an intentional listening gap and incurs model startup time on resume. Check whether memory returns, prior clips still play, and a new event arrives. |
| Keep one source, local SQLite and native WAV clips | WAV avoids transcoding on playback. Each 15-second mono clip uses about 1.44 MB. The bench preserves evidence for inspection. It stops early if the output filesystem falls below 128 MiB free. Measure clip growth before a long trial. |
| Keep benchmark detections comparable | Zero coordinates, fixed confidence, disabled daylight, dynamic threshold and multi-window confirmation filters make the same offline playlist usable year-round. Extra species can be reported. Reassess normal field filtering with real microphone audio. |
| Recover the process before considering a power cycle | The drill tests process recovery and local persistence. Check the actual device's watchdog, network-restart cron and any external plug policy before outage tests. A loss of internet alone should allow local recording to continue. |

## Metrics and graphs

| Output | What to compare |
| --- | --- |
| `run.json` | Hardware/OS, kernel, boot ID on Linux, source revision and local changes fingerprint, build options, fixture manifest hash and inference settings. |
| Replay `summary.csv` and one JSON per fixture | Target species, accepted windows, hits saved, p95 inference, recent-list and seek times, peak replay-process RSS. The integrity check reads the payload before timing begins, which can warm the file cache. Each JSON has prediction times, species, scores and individual timing samples. |
| Live `host.csv` and `lifecycle.csv` | Five-second samples. On Linux, available RAM, paging counters, daemon RSS, CPU seconds, daemon write bytes and SoC temperature when exposed. Includes free disk space, streamed bytes and phase. CPU and write counters reset with each daemon PID. Daemon RSS excludes the separate FFmpeg process. Available RAM reflects the whole board. |
| Live `live-summary.json` and `observations.csv` | Duration check, expected and extra species, clip linkage, last expected detection and restart evidence. Each observation has its ID, detection time, confidence, WAV filename and measured clip duration. A clip near startup can be shorter than 15 seconds while the capture buffer fills. The actual files are in `clips/`. |

For a species activity graph, extract the offline Bird Atlas and point `--atlas` at its folder. The exporter uses standard Python 3 on the Pi Zero 2 W. The SVG embeds the bird portraits and can be opened or inserted into a report on another device. Each CSV row contributes one detection. The chart shows up to ten species by count and keeps the reported name for birds outside the atlas.

```sh
python3 graph.py results/live-3t/observations.csv --atlas /path/to/bird-atlas --out activity.svg
```

For performance graphs, copy the results and `graph.py` to a workstation with Matplotlib, then run:

```sh
python3 graph.py results/replay-3t/summary.csv results/replay-2t/summary.csv --out replay.png
python3 graph.py results/live-3t/host.csv results/live-2t/host.csv --out live.png
```

For the first physical test, verify the eight replay verdicts, play a saved live WAV, then run the maintenance drill. Compare USB power stability, thermal throttling and unexpected restarts in a longer trial after the short tests pass. Budget storage from the observed bytes per hour before extending to an overnight or 72-hour run. A microphone disconnect, router outage and phone tap-to-audio timing each require a separate hardware or network trial.

BirdNET-Go is maintained by Tomi P. Hakala and contributors. The BirdNET model is by the Cornell Lab of Ornithology and Chemnitz University of Technology. Upstream notices are in `licenses/`. Test recordings retain the licenses and attribution listed alongside the fixtures.
