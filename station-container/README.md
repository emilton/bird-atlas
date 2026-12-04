# Bird Atlas station

The web atlas, field guide, saved detector profile, activity feed, recording retention and portrait renderer are shared with the Pi kit. The Linux Compose project runs on amd64 or arm64. Its default input is a camera stream and its default output is a virtual 32 × 128 OLED.

## Home-server routing

Use the private bookmark [Bird Atlas](http://bird-atlas/). Its relative redirect opens `/birds/` on the same hostname.

| Consumer | Example service on Linux | Observation store |
| --- | --- | --- |
| Private bookmark | Dedicated Tailscale device → private nginx → Compose atlas on loopback port 8765 | Compose volume `bird-atlas-station_data`, file `observations.db` |
| Online Bird Atlas | Forwarding worker → HTTPS origin → loopback proxy → the same website as the private bookmark | The same combined microphone histories, selector, settings and saved clips. |
| Home Assistant camera integration | Native BirdNET-Go and its forwarding timer. The companion Atlas listens on loopback port 18765. | `~/.local/share/birdnet-go/birdnet.db` and its sibling `clips/` |

Both recorders use the home camera. Each owns its profile, filtering policy, recordings and retention worker. The register totals can differ. Use the private bookmark to change the thresholds for the station shown on the public site. Status shows the recorder process, audio watchdog and most recent stored detection. A quiet recording period can have fresh audio and an older last detection.

The public origin retains its existing systemd name `bird-activity-demo.service`. The sample sightings have been retired from the home server. The station build reads the verified field guide and dashboard sources directly.

## Start a camera station

From the source checkout, run `python3 station-container/package.py`. The packager uses the offline field guide in `output/bird-atlas.zip` and builds the current station pages and renderer from source. Copy `output/bird-atlas-station.tar` to the server. From the directory containing the tar file, run the following.

```sh
tar -xf bird-atlas-station.tar
cd bird-atlas-station
install -d -m 700 inputs
(umask 077 && touch inputs/camera-url)
${EDITOR:-vi} inputs/camera-url
docker compose up --build -d
```

Enter the camera’s RTSP, RTSPS, HTTP or HTTPS stream URL as the only line of `inputs/camera-url`. The stream must carry audio and be reachable from the recorder container. A restream bound only to the host’s loopback interface needs an address reachable on the container network. The recorder reads the file as UID 1000. Docker excludes the inputs directory from the build context.

On the home server with the existing BirdNET camera, the following can populate a **new** URL file directly from its configured stream. Run it inside the extracted project after creating the private inputs directory, before the `touch` and editor commands.

```sh
(umask 077 && python3 - <<'PY'
from pathlib import Path
import yaml
cfg = yaml.safe_load((Path.home() / ".config/birdnet-go/config.yaml").read_text())
streams = [s for s in cfg["realtime"]["rtsp"]["streams"] if s.get("enabled")]
if len(streams) != 1:
    raise SystemExit("Select the intended stream manually.")
with Path("inputs/camera-url").open("x") as out:
    out.write(streams[0]["url"] + "\n")
PY
)
```

The default listener is private to the server. A direct SSH tunnel to port 8765 is useful for maintenance. For a trusted LAN, set `BIRD_ATLAS_BIND` to the server’s LAN address and `BIRD_ATLAS_HTTP_HOST` to the browser’s exact hostname and port in a Compose `.env` file. Set `BIRD_ATLAS_PORT` to change the published port and `BIRD_ATLAS_TIMEZONE` to change the default America/Chicago station time. Set the settings password interactively with `docker compose exec atlas python3 /opt/atlas/detector_settings.py --set-password`. The verifier persists in the profile volume. A fresh station requires this setup before public settings saves work.

[Station status](http://127.0.0.1:8765/birds/atlas/status.html) displays the same upright pixels the renderer sends to the panel, including boot, waiting, listening, identifications and sleep. It refreshes once per second while the page is visible. The example in the offline demo is labeled. Saving a detector profile takes effect on the next recorder start. Use `docker compose restart recorder` after saving settings or changing the URL. Check the services with `docker compose ps`.

The project creates its own volumes for observations, clips, detector settings and recorder configuration. The display frame lives in RAM. The recorder writes WAV clips and the retention worker applies the station’s 72-hour grace period and top-five rule. Use `docker compose down` to stop the station and keep its data. Existing native recorder data stays in its original location.

## Select the input and display independently

| Hardware | Compose option |
| --- | --- |
| Camera with virtual display | Use the base `compose.yaml`. |
| Local ALSA input | Add `-f compose.alsa.yaml`. Set `BIRD_ATLAS_ALSA_DEVICE` to the capture device name. It defaults to `RPi Codec Zero`. Configure the Pi mixer on the host first. |
| SSD1305 OLED on Pi Zero 2 W | Add `-f compose.oled.yaml`. Enable I²C on the host and set the numeric `I2C_GID` and `GPIO_GID` from `getent group i2c gpio`. This adapter uses I²C bus 1 at 0x3c and GPIO 4 for reset. |

For example, on a Pi with both peripherals, use the same file selection for subsequent Compose commands.

```sh
export I2C_GID=$(getent group i2c | cut -d: -f3)
export GPIO_GID=$(getent group gpio | cut -d: -f3)
docker compose -f compose.yaml -f compose.alsa.yaml -f compose.oled.yaml up --build -d
```

Choose one recorder and panel owner per physical device. The Pi’s native peripheral installer also supports the web preview with its existing systemd layout. Update both the station site and the OLED service to use the feature.

## Attach to the existing home recorder

On a Linux home server, the native user-service units in `native/` attach the same release to the running `birdnet-go.service`. The site reads its existing database and clips. The virtual display follows the recorder’s audio-level feed. The profile service imports the recorder’s current thresholds on first use and applies subsequent Atlas changes before the recorder starts. The camera connection, retention timer and sighting history belong to that recorder.

The installed release is at `~/.local/share/bird-atlas-container/current`, with `site.pyz` extracted into `atlas/`. The native website listens on loopback port 18765. From a Mac, `ssh -N -L 18765:127.0.0.1:18765 YOUR_SERVER` makes [Status](http://127.0.0.1:18765/birds/atlas/status.html) and [Settings](http://127.0.0.1:18765/birds/atlas/settings.html) available. Use `systemctl --user status bird-atlas-station-web bird-atlas-station-display` to check the services. Saved settings take effect on the next `birdnet-go.service` start.

## Recreate the home gateways

The release includes the private nginx template, Tailscale user units, public nginx template and public route allowlist in `gateway/`. With the station installed under `current`, extract its matching static site with `python3 -m zipfile -e site.pyz atlas` inside the release. On Ubuntu, render the gateway configuration as the service account into a new staging directory.

```sh
python3 gateway/render.py gateway-stage --owner-login "$TAILSCALE_LOGIN" --tailnet-host "$BIRD_ATLAS_TAILNET_HOST" --public-host "$BIRD_ATLAS_PUBLIC_HOST"
```

For the optional public gateway, set `BIRD_ATLAS_PUBLIC_HOST` to your public dashboard hostname. Set `BIRD_ATLAS_PUBLIC_ORIGIN` in the station environment to the corresponding HTTPS origin if that dashboard needs cross-origin status access. Set `TAILSCALE_LOGIN` to the settings owner's Tailscale login and `BIRD_ATLAS_TAILNET_HOST` to the dedicated Bird Atlas device's full MagicDNS name. The staged paths mirror `~/.config/`. Install the rendered files under the corresponding paths on a new host. Enable the `bird-atlas-tailscale` user service first, authenticate its dedicated socket as the `bird-atlas` device, then enable `bird-atlas-link`, `bird-atlas-bookmark` and `bird-activity-demo`. The public worker uses the existing HTTPS origin on the main Tailscale device, forwarded to loopback port 8798. The private gateway's write permission relies on identity headers supplied by Tailscale Serve.

Run the release check from a client that can reach the bookmark after an upgrade. It checks asset hashes, guide and settings pages, the register, status, saved settings and a byte range of an actual recording. Omit `--require-recording` when commissioning an empty station.

```sh
python3 verify.py http://bird-atlas/ --require-recording
python3 verify.py "https://${BIRD_ATLAS_PUBLIC_HOST}/" --require-recording
```

## Compare microphones on the home server

At the private bookmark, open **Settings → Microphones** to refresh connected capture inputs, name a microphone and turn monitoring on or off. The primary input is the configured camera audio stream. Additional inputs use their physical ALSA port and PCM device, so two identical microphones can be named independently. Reconnect a USB microphone to its original port to continue its history.

**Live feed** streams the selected input. Listening to a USB microphone pauses its analyzer and resumes it on disconnect if monitoring is still enabled. The camera can keep running during a preview. In Activity or Register, select an input or **All**. The All view shows combined activity for the selected hour, day or register date range. It counts distinct species and uses the highest-confidence report when different microphones detect the same species within five seconds. Select a microphone to see its individual counts. For a listening comparison, choose an interval when both inputs were monitoring.

**Settings → Station mode → Embedded mode** limits monitoring to the selected saved microphone and one BirdNET detector. Choose Save changes to apply it. Enhanced playback and live web spectrogram generation are disabled in both the UI and server. Who’s Calling? runs in the browser and remains available, with its media loaded only when opened. Switching back to full mode restores the saved monitoring preferences without removing recordings or history. The mode is stored separately from confidence settings in `station-mode.json` beside the detector profile.

In embedded mode, opening or interacting with either website pauses recognition and its audio capture processes completely. Each tab has a 60-second interaction lease; closing or hiding the last tab releases it, and an untouched page expires even while background data keeps refreshing. The recorder resumes after the last lease ends, with a short grace between linked pages. Audio during the pause is not recorded, and recognition needs time to initialize after restart. Full mode continues processing while the website is open. This applies to the MacBook Air whenever embedded mode is selected, as well as the Pi's native recorder.

**Playback → Original / Enhanced** applies to the featured recording and saved calls in the register. Enhanced is the initial full-mode listening preference and is remembered in this browser. It makes a temporary WAV copy with a 100 Hz high-pass filter, light spectral noise reduction and a fixed, peak-safe loudness adjustment. Original files and detector audio are unchanged. Copies are generated on demand, with one encoder at a time and a disposable cache limited to 32 clips or 64 MiB. If enhancement is unavailable, select Original. Both addresses use the same playback service.

Full mode shows a 320 × 112 monochrome spectrogram beside the selected recording's confidence and title. It covers the whole clip from 0–8 kHz and follows the Original/Enhanced preference. Images use the existing recording endpoint with `?spectrogram=1&playback=original` (or `enhanced`), share the single FFmpeg encoder limit, and have a disposable cache capped at 128 images or 4 MiB. Embedded mode hides these web images and rejects generation requests. The independent OLED spectrogram continues in both modes. Wiki field recordings have pre-rendered images bundled with their articles, so opening them requires no audio processing.

The camera keeps its original database and clips. Each enabled local input runs its own BirdNET process with its own SQLite database and clips under `~/.local/share/bird-atlas-microphones/state/<input>/data`. Pausing preserves that history. All analyzers share one confidence profile. Saving changes restarts the active analyzers together. Additional analyzers inherit the primary BirdNET model, position and detection filters. One retention worker serves all monitored stores. During concurrent monitoring, the controller searches for matches only when new detections arrive and keeps the decisions in a secondary database. A paused or disconnected input’s history can use saved matches. A one-microphone station runs no matcher. Both addresses open the same microphone UI and combined history. Online settings changes and live-feed grants use the existing station password; the private bookmark can also use the owner's verified tailnet identity.

The extension's installer publishes the one home website. It adds a Compose override on first installation and restarts the recorder, virtual display and retention worker only when runtime configuration or backend files change. Static dashboard updates preserve the running containers. Run it again after replacing the base home release. The recorder runs unprivileged with access to the sound devices. The embedded kit uses its existing single-recorder installation.

<a id="update-both-home-dashboards"></a>

## Update the home website

Stars in Activity and Register are shared by the station. **Settings → Phone alerts** enables Web Push separately on each device using the existing station password. On iPhone, open the online HTTPS site in Safari, choose Share → Add to Home Screen, then open that icon and enable notifications. Android supports enrollment from a compatible browser. The private `http://bird-atlas/` bookmark retains its hostname and can manage stars; phone enrollment uses the online address.

Alerts link to the exact microphone, date and saved clip. Only new recordings of starred species trigger alerts, with a 15-minute pause per species and device. Old detections are not replayed after starring or subscribing. The player’s Play button starts audio. Settings includes a test alert and a per-device off switch; expired subscriptions are removed automatically.

`bird-atlas-push.service` runs outside the detector containers and polls the shared day API only while devices are subscribed. The installer prepares pinned dependencies in `push-runtime-*`. Keep `state/push/vapid.pem` and `state/push/push.sqlite3` private and preserve them through upgrades and rollback: they hold the sender identity, shared stars, subscription management-token hashes and delivery receipts. The service unit and previous enabled/active state are included in restore metadata. Writes reuse the station password or verified-owner authorization; a subscribed browser also receives a per-device management token.

Build the paired release from the source checkout:

```sh
python3 -B station-container/microphones/package.py
```

For a preview-crop update on an existing installation, a complete verified installed-release snapshot can be supplied with `--installed-release PATH --preview-crops-only`. This changes the preview photo catalogue, reviewed focal-point handling and the affected asset URLs while preserving the snapshot's other website and backend files. It requires the installed wiki to contain the reviewed photo versions.

Transfer `output/bird-atlas-home-microphones.tar.gz` to a new staging directory on the home server, extract it there, and run `python3 -B install.py` as the station account. The bundle includes one `site/` directory for Activity/Register, Settings, Status and artwork. The online gateway forwards to this same site through the bookmark gateway; it has no separate website files. The installer verifies the shared revision and assets at both addresses, compares combined day/register data and playback, and restores the previous pointer and both gateway configurations if verification fails.

Run the installed checker after deployment or to diagnose drift:

```sh
python3 -B ~/.local/share/bird-atlas-microphones/current/install.py --check
```

Also open the online HTTPS address and test the day buttons and microphone selector. Both addresses must show the same build and selected microphone data. Artwork URLs carry content versions as well as the main JavaScript and CSS. The forwarding worker needs a separate publication only when its route allowlist changes.

Safari sharing and Copy link include the displayed bird's versioned photo identity in a `bird` query parameter. Activity and standalone clip pages declare that photograph in their initial Open Graph metadata through the bookmark gateway; Messages does not need JavaScript to discover it. Species articles declare their own guide photo, and general pages use the cardinal icon. The original image files and sizes are unchanged. A `--sharing-only --installed-release PATH` build updates the verified installed website's sharing behavior while preserving its other assets and recorder code.

Website releases keep one current 640-pixel photo and one range map per species, with no legacy thumbnails or separate cropped-photo files. Full-resolution photographs open at their credited online sources. Reference-recording spectrograms are pre-rendered by `field-guide/spectrograms.py` when their audio or rendering version changes; saved station-call spectrograms are generated when requested and kept in a bounded temporary cache. A `--media-cleanup-only --installed-release PATH` build removes unused thumbnail aliases while preserving the installed app and recorder code. The installer copies only manifest-listed assets and returns 404 for retired guide-image paths.

Installation and rollback use the base `.home-release.lock` followed by the microphone `.install.lock`. Successful releases save both gateway configurations, the Compose override, the previous dashboard link and base rollback metadata under `backups/home-site-before-dashboard-*`. Cleanup keeps the current and previous dashboard releases and any backend directory still mounted by the recorder, then applies base-release and Docker build-cache retention. The base gateway renderer preserves the paired includes when regenerating configuration.

The bundle installs the tracked `release_retention.py` as the home server's daily cleanup script after website health verification. Its previous contents and permissions have a separate backup referenced by the deployment metadata. Post-deployment cleanup releases the installer locks, then waits up to 30 seconds to reacquire the base lock before reading release or rollback state. If another deployment or health check still owns the lock, cleanup reports that it is deferred and leaves all releases intact for the daily timer. Other cleanup failures remain errors. `install.py --check` never installs or runs cleanup.
