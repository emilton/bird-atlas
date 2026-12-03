from array import array
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent / "codec-zero"))
import codec_zero as codec
import mqtt_setup


def write_take(path, channels, frames):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((channels, 2, codec.RATE, 0, "NONE", ""))
        samples = array("h", (sample for frame in frames for sample in frame))
        if sys.byteorder != "little":
            samples.byteswap()
        wav.writeframes(samples.tobytes())


class CodecZeroTest(unittest.TestCase):
    def test_mqtt_profile_is_private_and_updates_managed_configs(self):
        import detector_settings
        import station
        import yaml

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "bin").mkdir()
            (root / "bin/birdnet-go").touch()
            (root / "station.py").touch()
            config = root / "field.yaml"
            profile = root / "private" / "mqtt.json"
            settings = {"node":"birdatlas_123", "broker":"mqtts://local:8883",
                        "name":"Bird Atlas test", "username":"station", "password":"fixture", "ca":""}
            with patch.object(mqtt_setup, "profile_path", return_value=profile), \
                 patch.object(station, "ort_path", return_value=root / "libort"), \
                 patch.object(detector_settings, "read", return_value={
                     "threshold":.6, "overlap_s":.75, "species_thresholds":{}}):
                codec.configure(root, root / "data", config, managed=True)
                original = json.loads(config.read_text())
                self.assertNotIn("mqtt", original["realtime"])
                original["realtime"]["mqtt"] = {"retrysettings":{"maxretries":9}}
                config.write_text(yaml.safe_dump(original))
                mqtt_setup.save(settings, profile)
                self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
                codec.configure(root, root / "data", config, managed=True)
                saved = yaml.safe_load(config.read_text())
                mqtt = saved["realtime"]["mqtt"]
                self.assertEqual(saved["main"]["name"], settings["node"])
                self.assertTrue(mqtt["homeassistant"]["enabled"])
                self.assertEqual(mqtt["topic"], "birdatlas/123")
                self.assertEqual(mqtt["retrysettings"]["maxretries"], 9)
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                self.assertFalse(mqtt_setup.apply(saved, settings))
                mqtt_setup.save({}, profile)
                codec.configure(root, root / "data", config, managed=True)
                disabled = yaml.safe_load(config.read_text())["realtime"]["mqtt"]
                self.assertFalse(disabled["enabled"])
                self.assertFalse(disabled["homeassistant"]["enabled"])
                self.assertEqual(disabled["password"], "")

    def test_card_identity_and_preset_target_survive_renumbering(self):
        other = "card 0: USB [USB Audio], device 0: USB Audio\n"
        with self.assertRaises(ValueError):
            codec.capture_card(other)
        card = codec.capture_card(other + "card 3: Zero_1 [RPi Codec Zero], device 0: HiFi")
        self.assertEqual(card, "Zero_1")
        for preset in codec.PRESETS:
            with patch.object(subprocess, "run") as run:
                def check_state(argv, check):
                    self.assertTrue(check)
                    self.assertEqual(argv[-2:], ["restore", card])
                    self.assertTrue(Path(argv[3]).read_bytes().startswith(b"state.Zero_1 {"))
                run.side_effect = check_state
                codec.restore(card, preset)
                run.assert_called_once()

    def test_stereo_requires_signal_on_the_jack_channel_and_the_full_duration(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "sample.wav"
            write_take(path, 2, [(0, -3), (0, 3)] * (codec.RATE // 2))
            with self.assertRaisesRegex(ValueError, "Flat microphone"):
                codec.check_wav(path, 2, 1)
            write_take(path, 2, [(-3, 0), (3, 0)] * (codec.RATE // 2))
            codec.check_wav(path, 2, 1)
            with self.assertRaisesRegex(ValueError, "frames"):
                codec.check_wav(path, 2, 2)

    def test_record_aborts_on_xrun_and_preserves_previous_takes(self):
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work) / "bench.wav"
            with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "arecord")) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    codec.record("Zero", dest, 1, 1)
                self.assertIn("--fatal-errors", run.call_args.args[0])
                self.assertFalse(dest.exists())
            dest.write_bytes(b"earlier take")
            with self.assertRaises(FileExistsError):
                codec.record("Zero", dest, 1, 1)
            self.assertEqual(dest.read_bytes(), b"earlier take")
