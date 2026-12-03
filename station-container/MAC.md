# Install Bird Atlas on a Mac Pro

Use Docker Desktop with Linux containers and Docker Compose v2 on an Intel or Apple silicon Mac. Run `docker info` and `docker compose version` to confirm the engine is available. For continuous monitoring, keep the Mac awake and enable Docker Desktop to start at login.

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

The integration point is a one-line file named `inputs/camera-url`. The agent configuring the owner's Ring relay should supply a stable RTSP, RTSPS, HTTP, or HTTPS URL with a continuous audio track. The relay handles Ring authentication and renews any expiring sessions behind that URL.

With Docker Desktop, a relay on the Mac can be addressed as `host.docker.internal` if its listener accepts connections from Docker. For example, `rtsp://host.docker.internal:8554/doorbell` works when the relay advertises that port and path. For a relay on another home device, use its LAN address. Check the URL from inside the recorder container.

From the extracted station directory, copy the URL from a private file supplied by the relay. Replace the example file path below. Keep the enclosing `$HOME/.bird-atlas` directory at mode 700. The mounted subdirectory and URL file must be readable by the recorder's container user (UID 1000).

```sh
install -d -m 755 inputs
install -m 644 /path/to/private/relay-url inputs/camera-url
docker compose build recorder
docker compose run --rm --no-deps --user 1000:1000 --entrypoint sh recorder -ec '
  url=$(cat /inputs/camera-url)
  case "$url" in
    rtsp://*|rtsps://*) set -- -rtsp_transport tcp ;;
  esac
  ffprobe -v quiet "$@" -rw_timeout 10000000 -select_streams a:0 \
    -show_entries stream=codec_name -of csv=p=0 "$url" | grep .
'
docker compose up --build -d
docker compose ps
```

The probe should print an audio codec. If it prints none, check the relay's audio track, address, and availability before starting the recorder. Open [Station Status](http://bird-atlas/birds/atlas/status.html) to check the recorder. Once a bird has been saved, run `python3 verify.py http://bird-atlas/ --require-recording` and play the clip in the activity feed.

After replacing the URL or changing detector thresholds, run `docker compose restart recorder`. The database, clips, and profile live in Docker volumes. Stop with `docker compose down` and resume with `docker compose up -d` from the same directory.
