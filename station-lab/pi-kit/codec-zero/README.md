# Codec Zero microphone on the Bird Atlas station

For the green Raspberry Pi SC0366, a Zero 2 W running Raspberry Pi OS Lite 64-bit, and the Adafruit 4567 SSD1305 OLED in its factory I²C mode. Raspberry Pi OS supplies the audio driver. The DA7212 chip binds through the kernel's `dlg,da7213` compatible entry. Use the HAT EEPROM for discovery and the supplied ALSA mixer states for routing. [Raspberry Pi audio setup](https://www.raspberrypi.com/documentation/accessories/audio.html#attach-connect-and-configure) · [Kernel overlay](https://github.com/raspberrypi/linux/blob/rpi-6.12.y/arch/arm/boot/dts/overlays/iqaudio-codec-overlay.dts)

## Shared header

| Physical header pins | BCM GPIO | Use in this stack |
| --- | --- | --- |
| 3, 5 | 2 SDA, 3 SCL | Shared I²C bus 1. Codec control at `0x1A`, OLED frames and commands at `0x3C`. |
| 7 | 4 | OLED reset. Leave dedicated to the bonnet. A default-pin `w1-gpio` overlay would conflict here. |
| 12, 35 | 18, 19 | I²S bit clock and frame clock. |
| 38, 40 | 20, 21 | I²S data into the Pi from the codec and out of the Pi to the codec, respectively. |
| 16, 18, 13 | 23, 24, 27 | Codec green LED, red LED and pushbutton. |
| 27, 28 | 0, 1 | HAT ID EEPROM. The OLED uses the other I²C bus. |

The specified boards have compatible signal assignments. With power off, check pin 1 and continuity through the Codec P4 stacking header to the OLED, including supply, ground, SDA, SCL and reset. The enclosure uses the factory mic jack and an external PUI electret. Verify the harness signal/bias and return against a known working plug before fitting the capsule. Inserting the plug switches MIC2 from the onboard microphone to the jack. [Raspberry Pi GPIO and audio connections](https://www.raspberrypi.com/documentation/accessories/audio.html#raspberry-pi-codec-zero) · [Adafruit wiring and address](https://learn.adafruit.com/adafruit-2-23-monochrome-oled-bonnet/usage)

## First boot with the boards fitted

On a station prepared with the [combined offline bundle](../README.md#install-the-field-peripherals), the I²C setup, boot services, mixer preset and real capture configuration are already installed. Start with a powered-off assembly and check the two services after power-up. The manual steps below are also available for commissioning and standalone use.

1. For an existing kit, copy `birdnet-codec-zero.tar.gz` to the Pi and run `tar -xzf birdnet-codec-zero.tar.gz -C ~/birdnet-pi-test`. If your kit already includes `codec-zero/`, use the included copy. The Pi needs `alsa-utils` and, for the address check, `i2c-tools`. The detector uses the kit's existing Python and FFmpeg prerequisites.
2. Enable I²C with `dtparam=i2c_arm=on` in the active `[all]` section of `/boot/firmware/config.txt` and reboot if changed. Keep the existing USB gadget and display settings. Boot with the audio HAT attached.
3. Before starting the OLED, check the display address and bound codec driver. The first command should show `3c`; the second should resolve to the DA7213 driver. A bus scan can show `UU` at `1a` once Linux owns the codec. Run the final command as the ordinary recorder user. That account needs access to the capture device (normally via the `audio` group).

```sh
cd ~/birdnet-pi-test
i2cdetect -y 1 0x3c 0x3c
readlink /sys/bus/i2c/devices/1-001a/driver
python3 codec-zero/codec_zero.py check
```

If the capture card is missing, check `arecord -l`, the HAT identification in `/proc/device-tree/hat/product`, and header seating. For a verified SC0366 with unreadable EEPROM, back up the active boot config, use Raspberry Pi's explicit overlay fallback below under `[all]`, and reboot. Use a single audio overlay and remove any competing I²S sound card selection. Normal EEPROM detection needs only the I²C setting for the display. [Raspberry Pi hardware detection and fallback](https://www.raspberrypi.com/documentation/accessories/audio.html#check-hardware-version)

```ini
dtoverlay=
dtoverlay=rpi-codeczero
```

## Check the external microphone with the OLED running

Use the recorder account and stop any other audio capture first. Start the station OLED with its usual service so its panel refresh overlaps the recording. From the kit directory, take a stereo recording while making a recognizable sound near the external capsule. Listen to the **left** channel. The stereo preset places MIC2 on the left and MIC1 on the right. Compare with a second take made after unplugging the external mic to identify the onboard signal.

Before the first mixer change, save the original settings for rollback. Substitute the card ID printed by `check` for `Zero` if different.

```sh
/usr/sbin/alsactl -f "$PWD/before-codec.state" store Zero
python3 codec-zero/codec_zero.py mixer stereo
python3 codec-zero/codec_zero.py record --stereo --seconds 30 external-stereo.wav
```

Reconnect the external capsule and switch to the station's mono capture route. The official preset calls this “OnboardMIC” because the jack and onboard microphone share MIC2. It sends MIC2 to both ADC paths for mono capture. Run the 120-second take during the OLED listening, sleep and wake cycle. Check for the expected sound and usable level in the WAV. The check rejects ALSA overruns, incomplete captures and a constant MIC2 signal. It prints sample ranges to help spot clipping. Ambient noise alone cannot identify which capsule supplied the signal.

```sh
python3 codec-zero/codec_zero.py mixer mic
python3 codec-zero/codec_zero.py record --seconds 120 external-mono.wav
```

Persist the validated mixer settings with `sudo alsactl store Zero`, substituting the card ID printed by `check` if different. Raspberry Pi OS normally restores the system ALSA state at boot. Repeat a short recording after a cold boot to confirm. To roll back, use `alsactl -I -f "$PWD/before-codec.state" restore Zero` and store it again if needed. The two bundled presets are byte-for-byte copies from the pinned Raspberry Pi repository. [Official ALSA presets](https://github.com/raspberrypi/Pi-Codec/tree/963777f50d3d4155a8e83d404666f2df37b0f33c) · [ALSA capture options](https://manpages.debian.org/bookworm/alsa-utils/arecord.1.en.html)

## Start BirdNET-Go on the microphone

From the extracted kit, create a new configuration as the recorder user. It selects one local sound card by its ALSA display name, requests 48 kHz and exports mono WAV clips. It uses the kit's models and the station's saved overlap, confidence and species thresholds at generation time. To pick up a later profile change, generate a fresh configuration. The default database and clip paths match the station atlas. Pass `--data /absolute/test/directory` to keep a commissioning run separate from field sightings.

```sh
cd ~/birdnet-pi-test
python3 station.py check
python3 codec-zero/codec_zero.py configure field.yaml
./bin/birdnet-go --config "$PWD/field.yaml" serve
```

Stop the foreground recorder with Ctrl+C. For an existing managed BirdNET-Go configuration, set its `realtime.audio.sources` entry to the following and disable the bench fixture stream when switching to the physical microphone. The card name survives card-number changes across boots.

```yaml
realtime:
  audio:
    sources:
      - name: Codec Zero microphone
        device: RPi Codec Zero
        samplerate: 48000
        gain: 0
```

Point the OLED's `DATABASE` at the full path of `~/.local/share/bird-atlas/observations.db` and `CLIPS` at its sibling `clips` directory (expand `~` in systemd environment files). Confirm the daemon reports capture from the Codec Zero and that a field detection links to a playable WAV and appears on the OLED. For ongoing recording, run the kit's `retention.py --watch` worker on those paths after the database and clips exist. The generated config delegates retention to that worker. The existing `station.py live` command still plays the fixture playlist.

## Capture continuity during updates

OLED traffic uses I²C while audio uses I²S. Linux's ALSA ring buffer in Pi memory absorbs short delays while capture is active. The DA7212 exposes a live digital audio interface and has no documented recording store for replay after a recorder restart or reboot. An OS update can overlap capture while the driver and recorder keep running. To measure margin under load, use the timed WAV check during display refresh and the actual workload. A 10-second application buffer at 48 kHz, mono, 16-bit would need 960,000 bytes and a process that keeps draining ALSA throughout the delay. [DA7212 datasheet](https://www.renesas.com/en/document/dst/da7212-datasheet?r=1537346) · [Linux ALSA ring buffer](https://docs.kernel.org/sound/designs/timestamping.html)
