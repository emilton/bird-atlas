# Feature log

## Field-station build guide revision 10

December 2, 2026 · Compiled in the [22-page build guide](output/pdf/BirdNET-field-station-build-guide.pdf).

- Pages 8–9 show the solder sides of both adapters, the six USB wire colors, Micro-B pin assignments, the TRS bias resistor, and P4 header alignment and soldering. Both pages include unpowered continuity checks.
- The cover and primary assembly figures show the gray enclosure body and clear lid. The M4 posts and suction cups appear in the optional mount section on page 12.
- Pages 11 and 13 cover wire support and dry-fit checks. Both plugs point right in the clearance views, and the audio section retains the modeled 45° cant. The USB wire cross-sections are identified, and the audio drawing omits the neighboring USB adapter PCB.
- Page 4 points to the R10 rear-horn instructions on page 21, before the vent, microphone, or boards go in. Page 22 is the native US Letter landscape drill template for the outside end wall and bottom flange. Print at 100% and check the 25 × 25 mm square. [Standalone template](output/pdf/BirdNET-enclosure-drill-template.pdf) · [Installed horn fit](outputs/assembly-review-r10/Rear-horn-fit.png)
- Page 16 shows how to generate and print each station’s own setup label. The guide can be shared without the original station’s private QR.

The future GitHub release of the station source, hardware files, build guide and installation bundles remains planned.

## Whistle trial with the installed microphone

December 2, 2026 · Planned for microphone commissioning

The enclosure has no accessible shutdown button. Once the external microphone is installed, try the owner's planned whistle using the station’s normal detector settings. Note the time of each attempt from typical positions and check the reported species, confidence and clip, counting misses as well. Count each whistle once, even if it spans overlapping analysis windows. Use a separate test data directory to keep these detections out of the field history. [Microphone commissioning](station-lab/pi-kit/codec-zero/README.md)

If one label recurs, test a deliberately timed repeat as a possible graceful shutdown command. First log when the sequence would have triggered during whistle trials and during ordinary outdoor listening, including repeated calls from the identified species. A species label alone cannot distinguish the owner from a bird.

## Home-server station and OLED preview

Station Status shows the current portrait OLED frame beside the system readings and links to detector settings. The preview follows the renderer through startup, identifications and sleep. The [portable station bundle](output/bird-atlas-station.tar) runs the same offline field guide, activity feed, detector profile and retention worker on Linux amd64 and arm64. The [Compose setup](station-container/README.md) defaults to camera audio and a virtual display. Independent overrides select an ALSA microphone and the Pi’s SSD1305 panel.

## Detector confidence in Bird Atlas settings

Implemented December 1, 2026

The settings page uses three-second windows with 0.75 seconds of overlap and 0.60 global confidence as the starting baseline. Find a bird by common or scientific name to give it an individual cutoff. Removing a cutoff restores the global value. The USB-connected Pi keeps a history of saved changes and applies them to subsequent monitoring sessions. The live runner passes the profile to BirdNET-Go. Live and fixture replay sessions record their cutoffs.

Check the next baseline on separate field recordings that include local background noises. Compare expert-matched species and events, unmatched bird reports per hour, playable clips, CPU, available RAM, storage writes and temperature. Choose any species override using reviewed examples of that bird and the local sounds confused with it.

The initial calibration used Cornell’s annotated recordings. A separate 67-location study provides a reference for how confidence and overlap affect precision and recall across sites. [Cornell field recordings](https://zenodo.org/records/7079380) · [Global assessment of BirdNET settings](https://doi.org/10.1111/ibi.70013)

## Automatic switching between bird monitoring and the offline atlas

Requested December 1, 2026 · Backlog

The Raspberry Pi Zero 2 W normally runs BirdNET-Go and listens for birds. When the first visitor loads the atlas over the local network, the Pi should stop monitoring and switch fully to serving the website.

When the last visitor disconnects, the Pi should end the browsing session and automatically resume monitoring. A timeout should also return the Pi to monitoring if a browser disappears without sending a disconnect. Closing one visitor’s session should leave the atlas available to anyone still browsing.

Birds calling during a browsing session will go uncataloged. The timeout duration and whether it measures inactivity or total session time are open decisions.

### Buffering microphone audio during short CPU spikes

December 1, 2026 · Exploratory

Could the Pi keep capturing microphone audio in a small, bounded RAM buffer while it pauses BirdNET inference for a higher-priority task? After the task finishes, the detector would process the queued audio in order using its original capture timestamps. At the bench format of 48 kHz, mono, 16-bit PCM, 10 seconds of raw audio uses about 0.92 MiB and 30 seconds uses 2.75 MiB. Pausing inference would still leave the model in RAM.

Compare buffered and uninterrupted capture on the same recording, with bird calls before, during, and after a short burst of web activity. Measure dropped audio, missed or duplicate detections at window boundaries, peak RAM, and the time needed to catch up while new audio arrives. Include a pause longer than the buffer to see how the station handles and reports overflow. A long browsing session remains a separate case under the proposed mode switch.

## Phone-based Wi-Fi setup and fallback hotspot

Implemented on the Zero 2 W, December 1, 2026. The [offline Wi-Fi installer](output/bird-atlas-wifi-arm64.tar.gz) adds the phone setup form to Station settings. The device generates a private QR label on installation.

The Pi starts a WPA2-protected `BirdAtlas` hotspot when it cannot join a saved home network. Scanning the device label joins the hotspot. The Pi directs phone sign-in probes to Settings. The label also gives `http://birdatlas.local` for browsers opened manually.

Settings accepts a nearby or manually entered 2.4 GHz personal network. After submission, the phone can rejoin home Wi-Fi and reopen the same bookmark. The Pi publishes `birdatlas.local` on its wireless interface and keeps its existing USB hostname. Wi-Fi changes from the home LAN require the device setup code printed on the label.

NetworkManager saves the home profile after association and local IPv4 setup succeed. The station restores the same hotspot after a failed join or a lost home network. The recovery decision uses local link and address state, so it works with the router’s internet connection unplugged.

On the Zero 2 W, the physical radio advertised the setup hotspot and restored it with the same key after an unavailable-network test. The Wi-Fi listener redirected phone sign-in probes and the root URL to Settings. An independent barcode reader decoded the device label. Two isolated simulated radios on the Pi verified a WPA2 join, DHCP, local-name resolution and reconnecting with the saved profile. A phone scan and a join to the owner’s actual router remain the field checks.

## Microphone-free Pi installation and recovery trial

December 1, 2026 · Kit built and verified on the development workstation. Physical Pi qualification is pending.

The [64-bit Linux ARM kit](output/birdnet-go-pi-test-arm64.tar.gz) includes the BirdNET-Go daemon, models, six credited recordings, silence and the original two-minute soundscape. The [installation guide](station-lab/pi-kit/README.md) covers Raspberry Pi OS Lite, benchmark commands, metrics, graphing and the settings tradeoffs. The kit uses the working checkout at `2185590c83cb` with its existing local changes. A build-only overlay confines the backend listener to the device. The maintenance command operates independently of the atlas.

| Workstation test | Observed result |
| --- | --- |
| Fixed fixtures at two and three threads | Both runs recognized all six primary species, returned zero hits on silence and reproduced all five previously recorded soundscape windows. Per-window timings, hits and scores are saved in the [three-thread results](station-lab/benchmarks/pi-kit-macos-arm64/3-threads/summary.csv) and [two-thread results](station-lab/benchmarks/pi-kit-macos-arm64/2-threads/summary.csv). See the [graph](station-lab/benchmarks/pi-kit-macos-arm64/replay.png). |
| 175 seconds of uninterrupted live input | All six expected species appeared among eight detections, and all eight linked WAVs were readable. An additional Costa Rican Warbler label appeared. [Live evidence](station-lab/benchmarks/pi-kit-macos-arm64/live/live-summary.json) |
| 185-second run with a 15-second maintenance stop | All three pre-stop clips retained their IDs and paths. After restart, four new reports matched expected species. All eight linked WAVs were readable. An additional Brambling label appeared in this run. [Recovery evidence](station-lab/benchmarks/pi-kit-macos-arm64/maintenance/live-summary.json) · [Event times](station-lab/benchmarks/pi-kit-macos-arm64/maintenance/lifecycle.csv) |

Apple silicon supplied these measurements. The live runs used FFmpeg with its fallback for a missing optional FFprobe executable. Short clips just after startup or restart were about nine seconds while the capture buffer filled. The extra labels merit review with field recordings before adopting the bench's relaxed confirmation settings. Use three threads and 1.5 s overlap for the first Pi run, then compare two threads on the same card. Let paging, heat, missed reports and recovery on the board guide the field configuration.
