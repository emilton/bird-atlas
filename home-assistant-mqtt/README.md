# Home Assistant MQTT broker for a Bird Atlas Pi

The Pi recorder publishes bird detections using BirdNET-Go’s built-in MQTT discovery. Use an existing broker when available. The included installer provisions Mosquitto for one station on a Debian or Ubuntu host running Home Assistant with host networking.

1. Install the station peripheral bundle. On the Pi, print the stable recorder ID with `python3 ~/birdnet-pi-test/codec-zero/mqtt_setup.py --station-id`.
2. On the Home Assistant host, run `bash install.sh SERVER_LAN_IPV4 STATION_ID` as an ordinary user with sudo. Use a reserved LAN address for the server. The installer enables Mosquitto at boot, restricts the station account to its data and discovery topics, and creates separate passwords. They are kept under `~/.config/bird-atlas-broker/`, accessible to the installing user. Re-running with the same address and station keeps the credentials.
3. In Home Assistant, open **Settings → Devices & services → Add integration → MQTT**. Set the broker to `127.0.0.1`, port `1883`, and username `homeassistant`. Use the generated `homeassistant.password`. This listener is bound to the server’s loopback interface. Keep the default discovery prefix. [Home Assistant MQTT setup](https://www.home-assistant.io/integrations/mqtt/)
4. Transfer the public `server.crt` to the Pi over SSH. On the Pi, run the following commands with the server’s LAN address and the certificate path. Enter the generated `birdatlas.password` at the terminal prompt. For automated pairing, `--password-stdin` accepts a password over an SSH pipe.

```sh
python3 ~/birdnet-pi-test/codec-zero/mqtt_setup.py \
    --broker mqtts://SERVER_LAN_IPV4:8883 --username birdatlas --ca-file /path/to/server.crt
sudo systemctl restart bird-atlas-recorder@$(id -un)
```

The station verifies the broker certificate on port 8883. The installer issues a certificate valid for two years. Before expiry, renew the server certificate and distribute the new public certificate to the station. When UFW is active, the installer permits this port on the selected LAN interface from its connected subnet.

With the recorder running, Home Assistant discovers the station’s connectivity sensor and sensors for each audio source. To trigger on each bird call, subscribe to the detection topic printed by the setup command. For a Northern Cardinal, use `{{ trigger.payload_json.ScientificName == 'Cardinalis cardinalis' }}` as an automation template condition. The recorder publishes detections as live messages and retains the discovery configuration.

## Home Assistant dashboard

On the Home Assistant host, **Home → Bird Atlas** opens the sightings dashboard. **Bird Atlas last bird** also appears in the Home favorites. The view shows recorder connectivity and the five latest detections received by Home Assistant, with local recording links when BirdNET supplies a clip and detection ID. The station recordings button opens the Pi’s full archive. Playback requires access to the Pi on the home network.

The [sightings sensor](dashboard/sightings.yaml) subscribes to this station’s detection and status topics. Include it under Home Assistant’s `template:` integration. The [dashboard layout](dashboard/view.yaml) uses standard Home Assistant cards. Replace `YOUR_STATION_ID` in the example with the ID printed by `mqtt_setup.py --station-id`, then set the recorder connectivity entity and station URL for your installation. The sensor keeps its recent list across Home Assistant restarts. During a recorder outage it continues to show the last received sightings.

An unexpected disconnect triggers the broker’s offline last-will message. The tested BirdNET-Go build can leave the connectivity sensor showing its last online state after a graceful recorder shutdown.

To disable the Pi’s publishing, run the setup command with `--disable` and restart the recorder. To stop this dedicated broker on its host, run `sudo systemctl disable --now mosquitto`. Removing the MQTT integration from Home Assistant also affects any other devices subsequently added to that integration.
