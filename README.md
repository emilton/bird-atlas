# Bird Atlas

Bird Atlas listens for bird calls with BirdNET-Go and serves a private sightings log, playable clips, and an offline field guide at [http://bird-atlas/](http://bird-atlas/). The guide includes 421 species from the Greater Chicago and Greater Boston packs, with photos, range maps, and 420 credited field recordings.

**Upgrading an existing station?** Follow the [upgrade guide](UPGRADING.md) for the supported Linux home hub and Raspberry Pi paths, preserved data, and verification. The public source is [emilton/bird-atlas](https://github.com/emilton/bird-atlas).

For a Mac with a supported Docker Desktop installation, download the station bundle and checksum from the [GitHub release](https://github.com/emilton/bird-atlas/releases/latest) and follow the [Mac installation guide](station-container/MAC.md). A 2013 Mac Pro running Monterey or older without Docker needs a compatible native recorder and a macOS service adapter; that deployment is not validated by this release. See the [native macOS handoff](UPGRADING.md#older-intel-macos-without-docker).

## Build the bundle from a clone

From the repository root, run these commands with Python 3.9 or newer. All field guide media and the customized BirdNET-Go source are included. The first container build needs internet access for the base images and packages.

```sh
python3 -B field-guide/build.py
python3 -B field-guide/verify.py --archive
python3 -B station-container/package.py
```

The resulting `output/bird-atlas-station.tar` and `.tar.sha256` are the two files used in the Mac installation guide. To browse the field guide by itself, open `field-guide/dist/index.html` after the first command.

## Run the browser tests

With Node.js 18 or newer and npm, install the pinned development dependencies from the repository root:

```sh
npm ci
npm test
python3 -B field-guide/build.py
npm run test:guide
```

The lockfile pins jsdom 26.1.0 and its dependencies. `npm test` covers Activity, the call game, shared settings and home microphone/phone controls. `test:guide` checks the built offline field guide; pass an extracted guide directory with `npm run test:guide -- /path/to/bird-atlas`. Node.js, npm and `node_modules` are only needed for development tests; the Python website build and deployed station do not require them.

## Check a station release before publishing

Build from a clean checkout of the intended public commit. Check `git remote get-url origin`, `git status --short` and `git rev-parse HEAD` before building. Record that commit and the local installer checksum with the release. Keep home camera inputs and live station data on the station.

The packager removes the build account and group from each tar header, then reopens the finished archive. It checks the installer and embedded website against the allowed files and compares each packaged recording with its credited SHA-256. A failed check stops the build before it replaces the station installer.

For a public build, put distinctive private values such as the station’s full hostname, camera address and absolute home directory in a local file outside the checkout, one value per line. Set the file path before running the build commands above. The packager checks those exact strings in the installer contents, including the decompressed website.

```sh
export BIRD_ATLAS_PRIVATE_MARKERS="$HOME/.config/bird-atlas/private-release-markers.txt"
```

Sweep the public source and extracted installer (including the contents of `site.pyz`) with a secret scanner. Review new media and its embedded metadata. Upload the checked tar and checksum to a draft release tagged at the recorded commit. From the same checkout, download the draft into a fresh directory and compare it with the checksum saved **before** upload.

```sh
source_dir=$PWD
download_dir=$(mktemp -d)
gh release download "$RELEASE_TAG" --repo emilton/bird-atlas --dir "$download_dir" --pattern 'bird-atlas-station.tar*' &&
  cmp "$source_dir/output/bird-atlas-station.tar.sha256" "$download_dir/bird-atlas-station.tar.sha256" &&
  (cd "$download_dir" && shasum -a 256 -c "$source_dir/output/bird-atlas-station.tar.sha256") &&
  python3 -B station-container/check_bundle.py "$download_dir/bird-atlas-station.tar" --private-markers "$BIRD_ATLAS_PRIVATE_MARKERS"
```

Set `RELEASE_TAG` to the draft tag. Publish after these checks pass and the tag resolves to the reviewed commit. After publication, repeat the download and checksum check from the public release link.

## Project sources

- [Station services and Compose options](station-container/README.md)
- [Field guide, source data, and media credits](field-guide/README.md)
- [Regional photo packs and BirdNET-Go changes](regional-packs/INSTALL.md)
- [Raspberry Pi kit](station-lab/pi-kit/README.md) and [field station build guide](output/pdf/BirdNET-field-station-build-guide.pdf)

The source snapshot includes the project's regional-pack changes to BirdNET-Go at upstream revision `2185590c83cb21811d57efcdd1ac11d81acc6244`. The Compose recorder uses the separate image digest pinned in `station-container/Dockerfile`. Upstream license notices and individual media credits accompany their files.

The home Mac installation uses the local Compose service. To deploy the optional public-site worker, supply your own station origin and hosting manifest as described in the [public gateway guide](public-bird-atlas/README.md).

BirdNET-Go and the bundled BirdNET models carry noncommercial license terms. Each recording and photograph retains its individual license, including attribution, noncommercial, share-alike, or no-derivatives terms where specified. Credits are included in the field guide and source data. [BirdNET-Go license](birdnet-go/LICENSE) · [Recording credits](field-guide/data/audio.json) · [Regional photo packs](regional-packs/INSTALL.md)
