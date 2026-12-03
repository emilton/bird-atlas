# Install the regional photo packs

The Greater Chicago and Greater Boston archives work independently or together. Each contains the species index, a species CSV, an attribution CSV, the JPEGs, and checksums. BirdNET-Go's pack reader loads the index at startup and reads each requested JPEG directly from disk. The data directory can be mounted read-only for the pack files.

The companion [Bird Atlas](../field-guide/dist/index.html) has an article for each species, including habitat, natural history and local field-recording playback. To carry it to the station, extract [bird-atlas.zip](../output/bird-atlas.zip) and open the included index in a browser. Its articles use the same species codes as these packs.

## Prepare BirdNET-Go

Use the modified BirdNET-Go checkout supplied with this project. Stock BirdNET-Go at commit `2185590c83cb21811d57efcdd1ac11d81acc6244` understands its expiring provider cache and requires the included reader change to recognize these archives. The reader does not alter the station database or the acoustic model.

For an existing build pipeline, build this checkout as usual. For a clean checkout of the same revision, run `git apply --check /path/to/regional-pack-reader.patch` and then `git apply /path/to/regional-pack-reader.patch` before building. The project's local checkout already includes that patch.

For a 64-bit Raspberry Pi running Docker, you can build and export the image once on an internet-connected Docker build machine. From the modified `birdnet-go` source directory run:

```sh
docker buildx build --platform linux/arm64 --load -t birdnet-go:regional-packs .
docker save -o birdnet-go-regional-arm64.tar birdnet-go:regional-packs
```

Transfer the saved image and the desired regional archives to the Pi by USB or LAN. Import the image with `docker load -i birdnet-go-regional-arm64.tar`. Set the station's existing container or Compose service to use `birdnet-go:regional-packs` with its existing configuration, audio devices, ports and data volume. This is a locally built image tag. On a native installation, the same reader runs in a binary built from the modified source.

## Install the data

On a Pi using the standard installer's data volume, run the following from the directory containing the archives. Each extraction is independent. Adjust `station_data` if your station uses a different volume or working directory.

```sh
station_data="$HOME/birdnet-go-app/data"
mkdir -p "$station_data"
tar -xzf greater-chicago.tar.gz -C "$station_data"
tar -xzf greater-boston.tar.gz -C "$station_data"
```

Inside the container the resulting indexes live at `/data/regional-packs/greater-chicago/species.json` and `/data/regional-packs/greater-boston/species.json`. For a native installation, extract into the working directory of the BirdNET-Go process. If an update is replacing an installed pack, stop the application during extraction and start it again afterward.

## Choose offline behavior

Installed photos and credits take priority over the database image cache and the selected internet provider. They remain usable across restarts and after the normal cache expiration. Species outside the installed packs follow the station's usual image-provider policy.

For fully offline photo lookup, add `BIRDNET_IMAGE_PACKS_ONLY=true` to the BirdNET-Go process environment. In Compose, put it under the service's `environment` key and recreate the service to apply it. An unlisted bird will still be cataloged and its photo endpoint will return HTTP 404. Weather and other non-image integrations use their own settings.

## Verify at the station

Restart the pack-enabled BirdNET-Go service after installing or updating packs. From the Pi, with internet access disconnected, these commands exercise the same endpoints used by the dashboard. Adjust the port or path prefix if yours differs.

```sh
curl -fsS -o /tmp/cardinal.jpg 'http://127.0.0.1:8080/api/v2/media/species-image?name=Cardinalis%20cardinalis'
curl -fsS 'http://127.0.0.1:8080/api/v2/media/species-image/info?name=Cardinalis%20cardinalis'
```

The first response is a JPEG. The second gives the photographer and license. With a protected dashboard, use the signed-in dashboard to open a species photo and its credit. To verify every file in a pack, change into its extracted directory and run `sha256sum -c SHA256SUMS`.

## Coverage

The Chicago pack follows the Chicago Bird Alliance's nine-county footprint. Boston uses the five Massachusetts counties of Essex, Middlesex, Norfolk, Plymouth and Suffolk, plus the Harbor Islands checklist. Each pack's README documents its sources, dates and taxonomy decisions. The detection model can still log birds outside either reference list. The two archives contain many of the same species so either one can travel on its own.
