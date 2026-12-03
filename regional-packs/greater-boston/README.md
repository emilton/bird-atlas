# Greater Boston bird photo pack

279 regional species, each with a local 320 × 240 JPEG and photographer credit. Each row in [species.csv](species.csv) identifies its regional evidence. [credits.csv](credits.csv) gives the license as reported, license link, source image and local filename.

## Coverage

Coverage uses Essex, Middlesex, Norfolk, Plymouth and Suffolk counties. The county evidence comes from Mass Audubon's 2022 Bird-a-thon checklists. The National Park Service's year-round Boston Harbor Islands checklist adds coastal and offshore species and uses records through October 2017. These are dated regional references. Other birds may occur, particularly winter or rare inland visitors. [Mass Audubon county checklists](https://www.massaudubon.org/content/download/52680/file/CompleteCounty_Checklist2022_alpha.pdf) · [Boston Harbor Islands checklist](https://www.nps.gov/boha/getinvolved/supportyourpark/upload/BOHA_birds_11X17-zFold-2.pdf)

The photo pack supports the published scientific name and, when available, the name used by BirdNET v2.4. The [machine-readable index](species.json) records those names and each image's SHA-256 digest. Species with no matching label in this checkout's US-English v2.4 acoustic model are White-winged Scoter. They are available for photo lookup by scientific name.

## Photos and reuse

AviCommons supplies the thumbnails. The included JPEGs are unmodified copies of its 320-pixel images. Each photo retains its individual license. Many specify noncommercial use. The credits preserve AviCommons' original license string, including any version on a CC0 label, and point CC0 entries to the CC0 1.0 deed. Versionless attribution licenses link to the corresponding license family. [AviCommons project](https://github.com/rawcomposition/avicommons) · [Photo catalog](https://avicommons.org/latest.json)

## Installation

Extract the archive into the data directory of a pack-enabled BirdNET-Go build and restart it. The folder inside the data directory is `regional-packs/greater-boston/`. For a Docker station this is `/data/regional-packs/greater-boston/` inside the container. Set `BIRDNET_IMAGE_PACKS_ONLY=true` in the BirdNET-Go process environment to disable internet photo lookups for missing species.

From this folder, run `sha256sum -c SHA256SUMS` on the Pi to verify the installed files.
