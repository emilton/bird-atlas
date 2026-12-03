# Bird Atlas dashboard sources

The private bookmark and public dashboard serve the Compose station’s live sightings and saved calls. The station build uses the dashboard templates and shared assets in this directory. The sample dashboard is available as an offline fixture. [Private Bird Atlas](http://bird-atlas/) · [Public routing](../public-bird-atlas/README.md)

For an offline copy, run `python3 activity-mockup/package.py`. The species register opens on all sightings at the selected station. Date range, its date fields, and sort order travel together in a shared link. Choose All time, a day, a Monday–Sunday week, a month, a year, or an inclusive custom range. Totals, first and last sightings, and sorting use the selected station’s local dates. Saved calls appear when their sighting falls within the selection. The demo contains May 19–21, 2026 and uses sample confidence scores and excerpts of credited reference audio. The daily detection log uses the full reference recordings and their spectrograms. “Spotted!” features the rarest rated species detected during the selected day or hour using the checklist for Greater Chicago or the Boston Harbor Islands and the observation date. The latest detection breaks ties. Where every detection is unrated, the card shows the latest one and labels it unrated.

The [Pi recording policy](../station-lab/pi-kit/README.md#recording-retention) applies the 72-hour grace period and top-five rule to actual captured audio using BirdNET-Go's stored confidence scores.

On the home server, Compose runs retention against the bookmarked station. The separate user timer `bird-atlas-retention.timer` runs the same worker against the native Home Assistant recorder.


Settings and Status are standalone pages linked from Activity and the species index. Packaged pages live at `atlas/settings.html` and `atlas/status.html`. The old `#detector-settings` link redirects to Settings. Status reads the connected Pi through the existing loopback SSH tunnel and also opens directly on that tunnel. The site bundle contains no hardware readings.

The connected Status page shows the current upright OLED frame. The offline copy shows a labeled example. The [home-server deployment guide](../station-container/README.md) covers the shared live atlas, camera input and display adapters.

Open **Booper!** in the top navigation to play in the woodland. The packaged game draws from every field-guide species with a portrait and a recording. Tap a head or its name to hear the bird. The audio and artwork travel in the offline bundle. The game requests browser fullscreen when supported. An adult can leave with the browser’s Back command.

Booper! sizes each portrait from the species’ typical body mass. The compressed scale keeps hummingbirds visible alongside swans. The build takes mean mass from the atlas’s AVONET traits. For species missing a mean, it uses the midpoint of the published adult weight range. The atlas’s combined Willet entry spans the Saltmarsh and Prairie Willet ranges. [AVONET dataset](https://doi.org/10.6084/m9.figshare.16586228.v7) · [Supplemental ranges and Cornell sources](booper-mass-ranges.json)
