# Upgrade an existing Bird Atlas station

Use one reviewed revision from [emilton/bird-atlas](https://github.com/emilton/bird-atlas) for the website, backend and media. Keep the station's current settings and data paths. The installers retain the current site and one verified previous release; observations, recordings and their backups have separate retention policies.

## Build from the updated source

On a build computer with Python 3.9 or newer, update a clean checkout of the intended release and run from its root:

```sh
git pull --ff-only
python3 -B field-guide/build.py
python3 -B field-guide/verify.py --archive
```

The committed photos, audio, emoji, range maps and pre-rendered spectrograms make the normal build offline. Pillow and FFmpeg are needed only to regenerate image/audio-derived assets. Runtime audio enhancement needs FFmpeg. Existing recorder installations also retain their architecture-specific executable, inference libraries and model files.

Before changing a station, keep a consistent SQLite backup and its referenced clips, plus its private configuration. Use SQLite's backup facility or the recorder's normal shutdown procedure when taking that backup. Record the source revision and installer checksum. Keep private stream URLs, password verifiers, push keys and live data outside Git.

## Existing Linux home hub

This path requires the existing Linux/systemd home-hub layout: `~/.local/share/bird-atlas-container/current`, its nginx gateways, Docker Compose v2 and the station account's audio access. It is not a macOS installer or a bootstrap for an unrelated Compose project.

Build the complete single-site extension:

```sh
python3 -B station-container/microphones/package.py --public-origin https://atlas.example.org
```

Use the station's actual HTTPS origin in place of `https://atlas.example.org`, with no path, query, credentials or fragment. `BIRD_ATLAS_PUBLIC_ORIGIN` provides the same build setting; a bare build disables phone setup using `example.invalid`.

Transfer `output/bird-atlas-home-microphones.tar.gz` to the station. As its existing service account, extract it into a new private staging directory and run its installer:

```sh
umask 077
bird_atlas_stage=$(mktemp -d)
tar -xzf bird-atlas-home-microphones.tar.gz -C "$bird_atlas_stage"
python3 -B "$bird_atlas_stage/install.py"
python3 -B "$HOME/.local/share/bird-atlas-microphones/current/install.py" --check
```

The bundle contains one `site/` for both addresses. Installation preserves the station profile, microphones and their databases/clips. Keep `~/.local/share/bird-atlas-microphones/state/`, including `push/vapid.pem` and `push/push.sqlite3`: these preserve sender identity, shared stars and enrolled phones. The installer preserves gateway/password protection and rollback metadata, and coordinates cleanup with `.home-release.lock`. A full base-station replacement must be followed by this extension installation again.

Verify [http://bird-atlas/](http://bird-atlas/) and the station's configured HTTPS address show the same revision, microphone data, register and playable/downloadable clips. Settings and phone enrollment use the existing station password. A separate public station needs its own configured HTTPS origin and push identity; the included forwarding configuration is not automatic hosting for another account. See the [home-hub operations guide](station-container/README.md#compare-microphones-on-the-home-server).

## Existing Raspberry Pi

This path requires the existing ARM64 Pi kit at `~/birdnet-pi-test`, its model/runtime files, Python 3.9+, PyYAML and the enabled `bird-atlas-settings.service`. Native capture also needs the existing ALSA/Codec Zero configuration. Allow at least 1 GiB free for the installer, extracted site and staging, plus recording space.

Build and transfer the Pi installer and its checksum:

```sh
python3 -B station-lab/pi-kit/atlas-site/package.py --embedded
```

On the Pi, as the existing station user:

```sh
sha256sum -c bird-atlas-pi.pyz.sha256
python3 -B bird-atlas-pi.pyz
```

The installer preserves `~/.config/bird-atlas/` and the observation/clip directories, backs up the previous site/configuration, activates the new release and restarts the USB/loopback settings service. Its archived backend includes the new game/data/status code; copying HTML alone does not upgrade those APIs.

For a native Codec Zero recorder, the complete trusted ARM64 kit must also contain this revision's startup adapter and `station_mode.py`. Rebuild or obtain that kit from the same reviewed source, verify its archive and `SHA256SUMS`, and run `python3 station.py check` on the Pi before activation. Keep the previous kit for rollback and retain the existing private YAML, database and clip directories. Individual source-file copies invalidate the kit's integrity manifest. The startup adapter enforces one local input and one BirdNET model; a website-only upgrade does not replace it. Install the matching `peripherals/bird-atlas-recorder@.service` template and reload systemd when updating the native service. That template supplies two inference workers, `GOMEMLIMIT=96MiB` and `GOGC=50`; existing local drop-ins may override these values. Confidence thresholds and overlap stay in the saved station profile. Use Settings → Embedded mode → Save changes, then restart the existing recorder service to apply its saved profile.

When the native recorder and WLAN portal units are installed, run these under the existing station account:

```sh
systemctl --user restart bird-atlas-settings.service
sudo systemctl restart "bird-atlas-recorder@$(id -un).service"
sudo systemctl restart "bird-atlas-wlan@$(id -un).service"
```

The WLAN portal imports the installed server at startup, so both website wrappers must reload after an upgrade. Verify the USB address and the existing WLAN address return the same Activity script and guide assets. Check Activity loads after leaving the game, a selected bird's log is ordered by confidence, old clips play/download, a new detection is stored, and Status reports sample time/freshness. Embedded mode keeps the game/static guide available while disabling enhanced playback and live web spectrogram generation. Inference workers are threads within the single detector, not additional microphones. See the [Pi operations and rollback guide](station-lab/pi-kit/README.md#offline-bird-atlas-website).

The Pi installer also updates the native portal-priority controller when the native recorder unit is installed. This step requires noninteractive `sudo`; its files and service state are backed up with the website deployment before activation. In embedded mode, page entry and real interaction claim at most 60 seconds of priority per tab. Page exit releases the tab; an untouched visible page expires, and automatic health/activity/alert polling does not renew it. Recognition is stopped cleanly and resumed only if the controller owns that stop of a previously running, enabled recorder; no paused audio is backfilled. USB and WLAN share leases, which expire independently of the browser. Check `sudo systemctl status bird-atlas-portal-priority@$(id -un).service`. The deployment metadata records `native_portal_priority` for restoring matching controller files/service state; the [Pi operations guide](station-lab/pi-kit/README.md#offline-bird-atlas-website) has the rollback command. Rebuilt native kits include and checksum `portal_presence.py`, and the matching peripherals bundle installs the controller; preserve the trusted complete kit rather than patching its manifest manually.

## Older Intel macOS without Docker

The shared web UI, field guide, SQLite read paths and original-clip streaming are Python/static assets. The Linux home-hub and Pi installers above require Linux services and cannot be run as native macOS installers. This repository currently has no validated launchd installation for a 2013 Mac Pro on Monterey or older.

The receiving agent should first record the exact macOS version, Intel CPU features, existing BirdNET-Go executable/backend and library versions, service launcher, database schema/path and clip path. Keep a working recorder intact while checking compatibility. The Atlas data adapter expects BirdNET-Go's v2 SQLite tables (`detections`, `labels`, `label_types`, `taxonomic_classes`). Linux ALSA microphone discovery, systemd management and `/proc` status sampling need macOS adapters; phone alerts need an HTTPS enrollment backend and persistent sender state.

Upstream provides macOS binaries, but their inference-library and CPU requirements must be checked for that particular machine. Current ONNX Runtime defaults to a [macOS 13.3 deployment target](https://onnxruntime.ai/docs/build/inferencing.html), so a current default runtime cannot be assumed compatible with Monterey. A working compatible native binary/backend and a validated launchd/data adapter are prerequisites before describing this as a supported native upgrade. The common website improvements can be carried into that adaptation without replacing its saved observations or clips.
