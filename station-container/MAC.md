# Install Bird Atlas on a Mac Pro

These commands require Docker Desktop with Linux containers and Docker Compose v2 on a supported Intel or Apple silicon Mac. Docker supports the current and two preceding major macOS releases; check its [Mac requirements](https://docs.docker.com/desktop/setup/install/mac-install/#system-requirements). A 2013 Mac Pro running Monterey or older is outside that support window. Use the supported Linux/Pi paths in [the upgrade guide](../UPGRADING.md) instead of following the Docker commands on an unsupported Mac.

A native installation on older macOS would require an already-compatible BirdNET-Go inference backend and FFmpeg; that combination has not been validated by this release. The portable website alone does not supply a compatible inference binary.

On a supported Mac, run `docker info` and `docker compose version` to confirm the engine is available. For continuous monitoring, keep the Mac awake and enable Docker Desktop to start at login.

## Start the atlas

1. Download `bird-atlas-station.tar` and `bird-atlas-station.tar.sha256` from the same release, or build them with the repository README. From the directory containing both files, run:

   ```sh
   shasum -a 256 -c bird-atlas-station.tar.sha256
   install -d -m 700 "$HOME/.bird-atlas"
   tar -xf bird-atlas-station.tar -C "$HOME/.bird-atlas"
   cd "$HOME/.bird-atlas/bird-atlas-station"
   ```

2. For a new install, create `.env` here with the following contents. Adjust the time zone for this station. The loopback address serves browsers on this Mac.

   ```dotenv
   BIRD_ATLAS_HTTP_HOST=bird-atlas
   BIRD_ATLAS_PORT=80
   BIRD_ATLAS_BIND=127.0.0.1
   BIRD_ATLAS_TIMEZONE=America/Chicago
   ```

3. On this Mac, map `bird-atlas` to `127.0.0.1` in `/etc/hosts` using `sudoedit /etc/hosts`. The entry is `127.0.0.1 bird-atlas`. For access from other home devices, use the Mac's reserved LAN address for both the bind setting and a local DNS record named `bird-atlas`. Use that address for the Mac's own hosts entry too. If port 80 already serves a website, keep the Atlas on loopback port 8765 and configure that web server to proxy requests for `bird-atlas`, preserving the Host header.

4. Start the website and set its settings password. Docker Desktop may request permission to publish port 80.

   ```sh
   docker compose up --build -d atlas
   docker compose exec atlas python3 /opt/atlas/detector_settings.py --set-password
   curl -fsSL -o /dev/null -w '%{url_effective}\n' http://bird-atlas/
   ```

   Bookmark [Bird Atlas](http://bird-atlas/). The activity page opens at `/birds/` on the same hostname. The field guide works immediately. An empty sightings register is expected on a new station.

## Connect the doorbell audio

The integration point is a one-line file named `inputs/camera-url`. The recorder accepts RTSP, RTSPS, HTTP, and HTTPS sources that FFmpeg can decode. The source must keep delivering audio while nobody is opening Live View or pressing the doorbell. A stream with both video and audio is suitable; a video-only stream is not. RTSP inputs use TCP transport.

An always-on, audio-enabled RTSP restream is the working configuration used by the home station. For a relay on the same Mac listening on port 8554 with a stream named `doorbell`, the file would contain this single line:

```text
rtsp://host.docker.internal:8554/doorbell
```

The relay must actually provide that port and stream name; Bird Atlas does not create a Ring relay. For a relay on another device, replace the host with its reachable LAN hostname. The relay must accept connections from Docker, handle camera authentication, and renew any expiring upstream sessions behind the stable URL.

The Ring Video Doorbell Wired reported in [issue #2](https://github.com/emilton/bird-atlas/issues/2) did not provide a suitable continuous feed. Motion-event clips, finite recording-download URLs, and manually started Live View sessions do not meet the unattended-input requirement. A Ring relay is useful only if it maintains a continuous audio stream. HTTP/HTTPS sources must likewise remain live rather than ending after one clip.

From the extracted station directory, copy the URL from a private file supplied by the relay. Replace the example file path below. Keep the enclosing `$HOME/.bird-atlas` directory at mode 700. The mounted subdirectory and URL file must be readable by the recorder's container user (UID 1000).

```sh
install -d -m 755 inputs
install -m 644 /path/to/private/relay-url inputs/camera-url
docker compose build recorder
```

Before starting the recorder, test the source from the same container and user that will read it. This prints codec metadata and requires about ten seconds of decoded audio, even if it is quiet. The probe and decode processes have wall-clock limits of 15 and 20 seconds after the container starts. It discards the audio and suppresses decoder output so the private URL is not printed. The existing database and clips are untouched.

```sh
docker compose run --rm --no-deps -T --user 1000:1000 --entrypoint python3 recorder - <<'PY'
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

try:
    url = Path('/inputs/camera-url').read_text().strip()
except OSError:
    raise SystemExit('FAIL: inputs/camera-url is missing or unreadable by UID 1000.')
options = ['-rtsp_transport', 'tcp'] if urlsplit(url).scheme in ('rtsp', 'rtsps') else []
try:
    probe = subprocess.run(['ffprobe', '-v', 'quiet', *options,
        '-rw_timeout', '10000000', '-select_streams', 'a:0',
        '-show_entries', 'stream=codec_name,sample_rate,channels', '-of', 'json', url],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=True)
    streams = json.loads(probe.stdout).get('streams', [])
    if not streams:
        raise SystemExit('FAIL: the source has no readable audio track.')
    print('Audio track:', streams[0], flush=True)
except subprocess.TimeoutExpired:
    raise SystemExit('FAIL: the source did not answer the audio probe within 15 seconds.')
except (subprocess.CalledProcessError, ValueError):
    raise SystemExit('FAIL: the source could not be opened. Check the relay, URL, and authentication.')
try:
    decoded = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
        *options, '-rw_timeout', '10000000', '-i', url, '-map', '0:a:0',
        '-t', '10', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=True)
except subprocess.TimeoutExpired:
    raise SystemExit('FAIL: the source did not deliver continuous audio within 20 seconds.')
except subprocess.CalledProcessError:
    raise SystemExit('FAIL: audio decoding stopped. Check the relay and its audio format.')
seconds = len(decoded.stdout) / (16000 * 2)
if seconds < 9.5:
    raise SystemExit('FAIL: the stream ended early; a short event clip is not a continuous input.')
print(f'PASS: decoded {seconds:.1f} seconds of audio. No detections are required for this check.')
PY
```

After the source passes, start monitoring:

```sh
docker compose up --build -d
docker compose ps
python3 verify.py http://bird-atlas/
```

Use [Station Status](http://bird-atlas/birds/atlas/status.html) to distinguish input problems from a quiet station:

| Observation | Interpretation and next check |
| --- | --- |
| Missing/unreadable URL file, failed probe, or no audio track | The input is not ready. Fix the file, relay reachability, authentication, or missing audio track. Changing bird confidence will not repair it. |
| The probe works but decoding ends early or times out | The source is interrupted or finite. Fix session renewal and continuous streaming before relying on unattended monitoring. |
| Recorder is stopped/restarting, or Audio watchdog reports no healthy source | The recorder is not confirmed to be receiving live audio. Recheck the source from inside the recorder container. |
| Decode check passes and Audio watchdog reports a healthy source, but there are no detections | The input can be working in a quiet location. Check the selected microphone, actual bird activity, volume, and confidence settings; an empty register alone does not imply a disconnected microphone. |

The website smoke test can pass before any birds have been recorded; it is not a substitute for the audio check. After a bird has been saved, run `python3 verify.py http://bird-atlas/ --require-recording` and play the clip in Activity to confirm the complete recording path. See the [FFmpeg command documentation](https://ffmpeg.org/ffmpeg.html) and [Python timeout behavior](https://docs.python.org/3/library/subprocess.html#subprocess.run) for the bounded probe.

After replacing the URL or changing detector thresholds, run `docker compose restart recorder`. The database, clips, and profile live in Docker volumes. Stop with `docker compose down` and resume with `docker compose up -d` from the same directory.
