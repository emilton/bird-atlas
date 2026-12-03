# BirdNET portrait OLED

The enclosure drawing specifies the Adafruit 2.23-inch monochrome OLED Bonnet, product 4567, on page 14. Its SSD1305 accepts a 128 × 32 one-bit image. The renderer composes an upright 32 × 128 image and rotates the completed frame once for the panel. [Enclosure drawing](../output/RP1040BFC/Codec-Zero-prototype/Centered-vertical-stack/USB-data-clear-lid/USB-data-stack-and-build.pdf) · [Adafruit hardware](https://www.adafruit.com/product/4567) · [Adafruit driver setup](https://learn.adafruit.com/adafruit-2-23-monochrome-oled-bonnet/usage)

Startup plays the same three-second animation three times. Each pass opens with a Black-capped Chickadee’s song waveform. A sweep reveals its portrait above the stacked `birdnet/` wordmark. The model version, seven-character build commit and local-modification indicator stay readable throughout. The opening waveform uses 32 RMS amplitude measurements from the first 1.28 seconds of Jonathon Jongsma’s recording. [XC70185](https://xeno-canto.org/70185) · [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)

## Current screen on Status

The station publishes its upright frame in RAM before the next refresh. Status shows that image, a dark panel during sleep, or “Display unavailable” if the renderer stops. The native service selects the SSD1305 when present and uses the virtual display when the bonnet is absent. Set `BIRD_ATLAS_DISPLAY_DRIVER=ssd1305` or `virtual` in the OLED environment file to select one explicitly. The site and renderer run under the same account. Set `BIRD_ATLAS_SCREEN_FILE` in both services to share a different runtime path. The [container guide](../station-container/README.md) covers camera and ALSA input with either display.

## Display timing

| Trigger | What the OLED does |
| --- | --- |
| Startup completes and the recorder is ready | Shows the pulsing microphone, current local time and `listening` for 60 seconds. |
| First minute ends without a detection | Shows `Screen` above `OFF` for 5 seconds, then sleeps for 25 seconds. |
| Idle cycle | Wakes for 5 seconds of listening, then sleeps for 25 seconds. Repeats indefinitely. |
| New identification | Wakes immediately on the next database poll. Shows the bird, capture time and name for 60 seconds and adds the call plot as soon as the WAV is ready. Each new detection ID replaces the current bird and restarts the 60 seconds, including a second detection of the same species. |
| Bird's 60 seconds expire | Returns to listening for 5 seconds, then sleeps for 25 seconds and continues the idle cycle. |

Detections take priority during the initial listening minute, the one-time notice and every idle window. The recorder keeps running while the OLED sleeps. The runner powers the panel down with the SSD1305 display-off command and loads the next frame into display RAM before waking it. [Adafruit SSD1305 driver](https://github.com/adafruit/Adafruit_CircuitPython_SSD1305/blob/main/adafruit_ssd1305.py)

The bird and microphone share rows 4–35. Six clear rows separate the icon from the upper rule on row 42. The time and name sit between that rule and the lower rule on row 80, with five clear rows of padding inside the rules for a two-line name. The clock starts on row 48 and the name starts on row 59, continuing on row 68. For one-line names and `listening`, the clock and label move down four pixels together to center the group between the rules. Longer names page within two lines, and an overwide word scrolls. The 32 × 32 call plot occupies rows 86–117. Three clear rows separate it from the centered `Audio` caption on row 121.

## Wi-Fi while listening

While the listening footer is visible, the Pi requests Wi-Fi status in the background at most once every five seconds using the Linux `iw` utility. On a joined network, the footer shows the SSID and four signal-bar positions. A measured link lights at least one bar, with additional bars at −80, −70 and −60 dBm. Long network names scroll. When the Pi is hosting an active access point, four full bars and `Local` identify the station's own network. A disconnected radio shows a pixel X above `No WiFI`. If the status command is unavailable, the display shows `Wi-Fi ?`. [Linux Wireless link-status reference](https://wireless.docs.kernel.org/en/latest/en/users/documentation/iw.html#getting-link-status)

## Call spectrogram

A single background worker follows the current detection's `clip_name` in the WAV export directory. It centers a two-second window on `detected_at` (Unix seconds) relative to the recording's `begin_time` (Unix milliseconds), moving the window inside the file at either edge. When the timestamp lands in near-silent padding (peak below 32 PCM16 counts), the worker checks neighboring two-second windows up to six seconds away in the same recording. It computes the spectrogram once from the nearest window that clears that threshold. If every window is quiet it keeps the original one. Older rows with a missing capture start use the middle of their own clip. Each column spans 62.5 ms and each row spans 250 Hz. Time runs left to right and frequency rises from 0 to 8 kHz. A short-time Fourier transform finds the strongest component in each cell. A level threshold lights prominent components in white. Short clips are padded with silence on the right. While a WAV is being saved, the bird and its timestamp appear immediately. The worker retries while the identification is on screen and caches the finished tile for that detection. A newer detection drops the preceding plot and any late result from its worker.

## Examples

The times and Wi-Fi readings in the examples are illustrative. The build information comes from the Pi's saved run manifest. The behavior replay shows startup at 2× and monitoring at 10×. At station time 01:52 a Blue Jay wakes the dark panel. At 02:17 a Northern Cardinal takes over and receives a full minute. The elapsed timer and countdown beside the OLED are preview annotations. All previews use the panel renderer. [Launch animation](../output/station-oled/launch-preview.gif) · [Example screens](../output/station-oled/portrait-examples.png) · [Full animated replay](../output/station-oled/portrait-replay.gif) · [Native 32 × 32 cardinal spectrogram](../output/station-oled/northern-cardinal-spectrogram-32.png)

The three example plots are one-bit adaptations of excerpts from these recordings under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

- Blue Jay, 1–3 s, recorded by Melani Sleder. [XC356764](https://xeno-canto.org/356764)
- Northern Cardinal, 12–14 s, recorded by Matt Wistrand. [XC415887](https://xeno-canto.org/415887)
- Belted Kingfisher, 2–4 s, recorded by Paul Marvin. [XC448752](https://xeno-canto.org/448752)

To regenerate the previews from the project root, use Python 3, Pillow 9.1 or later, NumPy 1.20 or later and FFmpeg. Pass `--ffmpeg /path/to/ffmpeg` if the decoder is outside your search path.

```sh
python3 station-oled/examples.py
```

## Prepare the service locally

Run `python3 station-oled/package_service.py` in the project root to create `output/station-oled/birdnet-oled.tar.gz`. It contains the systemd unit, configuration example, renderer, 32-pixel portraits, artwork credits and regional species mappings. The installed recorder supplies the build manifest, model labels, database and exported audio. A species without artwork gets a question-mark icon.

## Install on Raspberry Pi OS

For a Bird Atlas station with the SC0366, use the [combined offline installer](../station-lab/pi-kit/README.md#install-the-field-peripherals). It installs the driver dependencies, connects the panel to the recorder’s actual ALSA state, and configures the shared station database and audio paths. The standalone procedure below is for other recorder installations.

When stacked with the SC0366 Codec Zero, keep the bonnet on I²C bus 1 at `0x3C` with reset on GPIO 4. Codec control shares GPIO 2 and 3 at `0x1A`, and microphone samples use GPIO 18–21. The [Codec Zero integration guide](../station-lab/pi-kit/codec-zero/README.md) includes the physical pin map and a recording test to run during OLED refresh and wake.

These steps apply when the bonnet is fitted and the recorder's live paths are known. The selected Adafruit #4567 uses the SSD1305 over I²C with GPIO 4 for reset. The unit runs as the recorder's ordinary Linux user with the `i2c` and `gpio` groups. It can start before the recorder and show its waiting screen while the database becomes available. [Adafruit bonnet setup](https://learn.adafruit.com/adafruit-2-23-monochrome-oled-bonnet/usage) · [SSD1305 driver 1.4.6](https://pypi.org/project/adafruit-circuitpython-ssd1305/1.4.6/)

Copy the archive to the Pi. The package commands below require a configured package source or a local mirror. On the USB-only bench image, stage the dependencies offline or provide package access at installation. Raspberry Pi OS supplies the GPIO bindings. Use its prebuilt Pillow and NumPy packages in a virtual environment shared with the system packages.

```sh
sudo tar --no-same-owner -xzf birdnet-oled.tar.gz -C /opt
sudo apt-get install --no-install-recommends python3-venv python3-pil python3-numpy python3-sysv-ipc iw
sudo python3 -m venv --system-site-packages /opt/birdnet-oled/venv
sudo /opt/birdnet-oled/venv/bin/python -m pip install --no-cache-dir adafruit-circuitpython-ssd1305==1.4.6
sudo raspi-config nonint do_i2c 0
cd /opt/birdnet-oled/station-oled
sudo install -m 0644 birdnet-oled@.service /etc/systemd/system/
sudo cp -n birdnet-oled.conf.example /etc/birdnet-oled.conf
sudoedit /etc/birdnet-oled.conf
```

Set `DATABASE` and `CLIPS` to the same active v2 SQLite database and PCM16 WAV export directory used by BirdNET-Go. The packaged paths are examples. Each kit bench run has its own database and clips under its output directory. Set `BUILD_MANIFEST` and `LABELS` to the installed recorder's files. The default portrait rotation is 90 degrees. Select 270 for the opposite short edge.

For the station account named `birdnet`, enable the unit and inspect its startup log with the following commands. Substitute the recorder's account name after the `@` on another installation.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now birdnet-oled@birdnet.service
systemctl status birdnet-oled@birdnet.service
journalctl -u birdnet-oled@birdnet.service -b -n 30
```

The service reads SQLite at most once per second after startup and waits a full second after presenting each frame. Identical frames skip the I²C transfer. Sleep sends the panel-off command once, and database polling continues. NumPy loads on the first available WAV. The service computes one plot at a time in small FFT batches, limits numerical libraries to one thread and runs at a lower scheduling priority than the recorder. A service stop powers down the OLED. After configuration changes, use `sudo systemctl restart birdnet-oled@birdnet.service`.
