# Greater Chicago bird photo pack

407 regional species, each with a local 320 × 240 JPEG and photographer credit. Each row in [species.csv](species.csv) identifies its regional evidence. [credits.csv](credits.csv) gives the license as reported, license link, source image and local filename.

## Coverage

The Chicago Bird Alliance checklist covers Cook, DuPage, Grundy, Kane, Kendall, Lake, McHenry and Will counties in Illinois and Lake County in Indiana. Both its main checklist and its rare-bird appendix are represented. The source was revised in 2021 and published online in 2022. [Regional checklist](https://chicagobirdalliance.org/blog/2022/4/birds-of-the-greater-chicago-area-checklist7)

The pack counts unique species in the AviCommons taxonomy. It counts the twice-listed Yellow-breasted Chat once and merges Common and Hoary Redpoll under Redpoll, retaining both BirdNET v2.4 lookup names. The source's unresolved California/Woodhouse's Scrub-Jay record stays unresolved. The two identification groups “Alder/Willow Flycatcher” and “empidonax species” have no unique species photo. Alder and Willow Flycatchers each have their own named entry.

The photo pack supports the published scientific name and, when available, the name used by BirdNET v2.4. The [machine-readable index](species.json) records those names and each image's SHA-256 digest. Species with no matching label in this checkout's US-English v2.4 acoustic model are Ancient Murrelet, Ivory Gull, Long-billed Murrelet, White-winged Scoter. They are available for photo lookup by scientific name.

## Photos and reuse

AviCommons supplies the thumbnails. The included JPEGs are unmodified copies of its 320-pixel images. Each photo retains its individual license. Many specify noncommercial use. The credits preserve AviCommons' original license string, including any version on a CC0 label, and point CC0 entries to the CC0 1.0 deed. Versionless attribution licenses link to the corresponding license family. [AviCommons project](https://github.com/rawcomposition/avicommons) · [Photo catalog](https://avicommons.org/latest.json)

## Installation

Extract the archive into the data directory of a pack-enabled BirdNET-Go build and restart it. The folder inside the data directory is `regional-packs/greater-chicago/`. For a Docker station this is `/data/regional-packs/greater-chicago/` inside the container. Set `BIRDNET_IMAGE_PACKS_ONLY=true` in the BirdNET-Go process environment to disable internet photo lookups for missing species.

From this folder, run `sha256sum -c SHA256SUMS` on the Pi to verify the installed files.
