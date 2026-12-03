# Bird Atlas station

The web atlas, field guide, saved detector profile, activity feed, recording retention and portrait renderer are shared with the Pi kit. The Linux Compose project runs on amd64 or arm64. Its default input is a camera stream and its default output is a virtual 32 × 128 OLED.

## Home-server routing

Use the private bookmark [Bird Atlas](http://bird-atlas/). Its relative redirect opens `/birds/` on the same hostname.

| Consumer | Example service on Linux | Observation store |
| --- | --- | --- |
| Private bookmark | Dedicated Tailscale device → private nginx → Compose atlas on loopback port 8765 | Compose volume `bird-atlas-station_data`, file `observations.db` |
| Public Bird Atlas | Sites worker → HTTPS origin → nginx on loopback port 8798 | The same Compose API and clips. Static files come from the installed release’s `atlas/site`. |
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
