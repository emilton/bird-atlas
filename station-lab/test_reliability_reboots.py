"""Regression coverage for scoring an intentional reboot without excusing unrelated outages."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import wave

from reliability_reboots import checkpoint_clips, stable_gap, station_recoveries, external_recoveries
from reliability_soak import summarize_client
from reliability_pi_hub import fixture_health_error, summarize_visits
from datetime import datetime, timezone
from reliability import sd_fault_messages


def iso(stamp):
    return datetime.fromtimestamp(stamp,timezone.utc).isoformat()


class RebootTests(unittest.TestCase):
    def test_sd_guard_distinguishes_storage_faults_from_normal_recovery_and_wifi(self):
        self.assertEqual(sd_fault_messages('mmc0: new high speed SDHC card\nEXT4-fs (mmcblk0p2): recovery complete\nmmc1: timeout waiting for hardware interrupt\nmmc0: host does not support reading read-only switch, assuming write-enable'), [])
        for line in ('mmc0: timeout waiting for hardware interrupt', 'mmcblk0: error -84 transferring data',
                     'EXT4-fs error (device mmcblk0p2): bad block', 'Buffer I/O error on dev mmcblk0p2'):
            self.assertEqual(sd_fault_messages(line), [line])
    def test_playing_an_old_clip_cannot_certify_live_capture(self):
        row = {"clip_id": 7, "recorder": "Running", "audio": "1 of 1 sources healthy"}
        self.assertIsNone(fixture_health_error(row, 240))
        self.assertIn("No new playable", fixture_health_error(row, 300))
        self.assertIn("Recorder", fixture_health_error(dict(row, recorder="Unavailable"), 0))
        self.assertIn("audio", fixture_health_error(dict(row, audio="0 of 1 sources healthy"), 0))

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        (self.out/"reboot-events").mkdir()
        (self.out/"state/clips").mkdir(parents=True)
        (self.out/"state/clips/a.wav").write_bytes(b"test")
        (self.out/"last-boot").write_text("second")
        self.marker = dict(slot=100,requested=101,boot="first",max_id=1,
                           clips={"1":["a.wav",hashlib.sha256(b"test").hexdigest()]})
        (self.out/"reboot-events/100.json").write_text(json.dumps(self.marker))
        self.screens = [(96,"first",{},"home"),(145,"second",{"state":"awake","age_s":1},"home")]
        self.linked = [(90,"owl",True,1,"a.wav"),(240,"owl",True,2,"b.wav")]
        self.plan = {"slots":[100],"end":600}

    def evaluate(self):
        return station_recoveries(self.out,self.plan,self.screens,[("second",200)],self.linked,{"owl"})

    def test_command_and_new_recording(self):
        events, failures = self.evaluate()
        self.assertEqual(failures,[])
        self.assertEqual(events[0]["call_at"],240)
        wifi = [dict(utc=iso(110),error="down"),dict(utc=iso(159),mode="home",status=200)]
        visits = [dict(utc=iso(180),due=180,clip_id=1),dict(utc=iso(300),due=300,clip_id=2)]
        self.assertEqual(external_recoveries(events,wifi,visits),[])
        self.assertEqual(events[0]["playback_at"],300)
        self.assertTrue(external_recoveries(events,wifi,visits[:1]))

    def test_checkpoints_complete_clips_while_new_export_is_in_progress(self):
        root = self.out / "state/clips"
        for i in range(1, 5):
            with wave.open(str(root / f"{i}.wav"), "wb") as clip:
                clip.setparams((1, 2, 48000, 0, "NONE", ""))
                clip.writeframes(b"\x00\x01" * 128)
        unfinished = root / "4.wav"
        unfinished.write_bytes(unfinished.read_bytes()[:-6])
        self.assertEqual(list(checkpoint_clips(root, [(i, f"{i}.wav") for i in (5, 4, 3, 2, 1)])),
                         ["3", "2", "1"])

    def test_lost_clip_and_unscheduled_boot_fail(self):
        (self.out/"state/clips/a.wav").write_bytes(b"damage")
        self.screens.append((350,"third",{},"home"))
        _, errors = self.evaluate()
        self.assertTrue(any("boot IDs" in err for err in errors))
        self.assertTrue(any("recording changed" in err for err in errors))

    def test_missing_command_or_new_call_fails(self):
        self.linked.pop()
        self.assertTrue(self.evaluate()[1])
        (self.out/"reboot-events/100.json").unlink()
        self.assertTrue(self.evaluate()[1])

    def test_last_executed_reboot_can_recover_before_a_skipped_slot(self):
        self.plan["slots"].append(400)
        events, failures = self.evaluate()
        self.assertEqual(events[0]["boot_after"], "second")
        self.assertEqual(events[0]["call_at"], 240)
        self.assertTrue(any("command at epoch 400" in f for f in failures))
        self.assertFalse(any("Reboot 100:" in f for f in failures))

    def test_abrupt_requires_signal_receipt_and_checked_dirty_database(self):
        mode = "kill-fixture-then-reboot"
        self.plan["fault_mode"] = mode
        self.marker.update(fault_mode=mode, target_processes={"42": "birdnet-go"})
        marker = self.out / "reboot-events/100.json"
        marker.write_text(json.dumps(self.marker))
        self.assertTrue(self.evaluate()[1])
        marker.with_suffix(".kill").write_text(json.dumps({"signal": "SIGKILL", "delivered": 102}))
        self.assertTrue(self.evaluate()[1])
        segment = self.out / "second"
        segment.mkdir()
        (segment / "storage-start.json").write_text(json.dumps(
            {"previous": "running", "checked_existing_database": True}))
        events, failures = self.evaluate()
        self.assertEqual(failures, [])
        self.assertTrue(events[0]["startup_database_check"])

    def test_exclusions_end_on_recovery(self):
        self.assertEqual(stable_gap([0,10,70,120],0,120,[(10,70)]),50)
        event = dict(requested=60,wifi_at=120,website_at=121,playback_at=180)
        rows = [dict(utc=iso(t),status=200,mode="home",latency_ms=20) if not 60<=t<120
                else dict(utc=iso(t),error="down") for t in range(0,300,5)]
        log = self.out/"client.jsonl"
        log.write_text("\n".join(json.dumps(row) for row in rows))
        self.assertTrue(summarize_client(log,0,300,[event])["client_checks_passed"])
        visits = [dict(utc=iso(t),due=t,clip_id=t) for t in range(0,300,60)]
        visits[1] = dict(utc=iso(60),due=60,error="down")
        self.assertTrue(summarize_visits(visits,0,300,[event])["pi_hub_checks_passed"])
        visits[-1] = dict(utc=iso(240),due=240,error="down")
        self.assertFalse(summarize_visits(visits,0,300,[event])["pi_hub_checks_passed"])
        rows[-1] = dict(utc=iso(295),error="down")
        log.write_text("\n".join(json.dumps(row) for row in rows))
        self.assertFalse(summarize_client(log,0,300,[event])["client_checks_passed"])


if __name__=="__main__":
    unittest.main()
