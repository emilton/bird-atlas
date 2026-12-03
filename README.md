# Bird Atlas

Bird Atlas listens for bird calls with BirdNET-Go and serves a private sightings log, playable clips, and an offline field guide at [http://bird-atlas/](http://bird-atlas/). The guide includes 421 species from the Greater Chicago and Greater Boston packs, with photos, range maps, and 420 credited field recordings.

**Installing on a Mac Pro?** Download the station bundle and its checksum from the [GitHub release](https://github.com/emilton/bird-atlas/releases/latest), then follow the [Mac installation guide](station-container/MAC.md). The atlas can run while you set up a stream. For a Ring doorbell, the recorder accepts a continuous audio stream from a relay on your network.

## Build the bundle from a clone

From the repository root, run these commands with Python 3.9 or newer. All field guide media and the customized BirdNET-Go source are included. The first container build needs internet access for the base images and packages.

```sh
python3 -B field-guide/build.py
python3 -B field-guide/verify.py --archive
python3 -B station-container/package.py
```

The resulting `output/bird-atlas-station.tar` and `.tar.sha256` are the two files used in the Mac installation guide. To browse the field guide by itself, open `field-guide/dist/index.html` after the first command.

## Project sources

- [Station services and Compose options](station-container/README.md)
- [Field guide, source data, and media credits](field-guide/README.md)
- [Regional photo packs and BirdNET-Go changes](regional-packs/INSTALL.md)
- [Raspberry Pi kit](station-lab/pi-kit/README.md) and [field station build guide](output/pdf/BirdNET-field-station-build-guide.pdf)

The source snapshot includes the project's regional-pack changes to BirdNET-Go at upstream revision `2185590c83cb21811d57efcdd1ac11d81acc6244`. The Compose recorder uses the separate image digest pinned in `station-container/Dockerfile`. Upstream license notices and individual media credits accompany their files.

The home Mac installation uses the local Compose service. To deploy the optional public-site worker, supply your own station origin and hosting manifest as described in the [public gateway guide](public-bird-atlas/README.md).

BirdNET-Go and the bundled BirdNET models carry noncommercial license terms. Each recording and photograph retains its individual license, including attribution, noncommercial, share-alike, or no-derivatives terms where specified. Credits are included in the field guide and source data. [BirdNET-Go license](birdnet-go/LICENSE) · [Recording credits](field-guide/data/audio.json) · [Regional photo packs](regional-packs/INSTALL.md)
