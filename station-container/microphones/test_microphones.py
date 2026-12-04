"""Exercise history aggregation, duplicate clip IDs and one-input operation."""
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "station-lab/pi-kit"))
import activity
import inputs
import matches


class MicrophoneTests(unittest.TestCase):
    def test_mac_capture_labels_distinguish_the_default_and_preserve_device_identity(self):
        digital = {"label":"Apple T2 Audio", "detail":"Digital Mic · pci-a", "selector":":0,1", "capture":"plughw:0,1"}
        codec = {"label":"Apple T2 Audio", "detail":"Codec Input · pci-a", "selector":":0,3", "capture":"plughw:0,3"}
        usb = {"label":"Snowball", "detail":"USB Audio · usb-a", "selector":":2,0", "capture":"plughw:2,0"}
        devices = {"digital":digital, "codec":codec, "usb":usb}
        result = inputs.display_devices(devices)
        self.assertEqual(set(result), set(devices))
        self.assertEqual(result["digital"]["label"], "Mac built-in microphone")
        self.assertIn("Default built-in Mac input", result["digital"]["detail"])
        self.assertTrue(result["codec"]["alternative"])
        self.assertEqual(result["codec"]["capture"], codec["capture"])
        self.assertEqual(result["usb"], usb)
        self.assertEqual(digital["label"], "Apple T2 Audio")
        self.assertFalse(inputs.display_devices({"codec":codec})["codec"]["alternative"])

    def test_duplicate_local_ids_and_filtered_register(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(activity, "BASE", Path(temp).resolve()):
            zone = ZoneInfo("America/Chicago")
            now = datetime(2026, 12, 2, 14, tzinfo=zone)
            for key, score in (("a", .7), ("b", .85)):
                data = Path(temp) / key / "data"
                (data / "clips").mkdir(parents=True)
                (data / "clips/call.wav").write_bytes(key.encode())
                with sqlite3.connect(data / "observations.db") as db:
                    db.executescript("""
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE detections(id INTEGER, label_id, detected_at, confidence, clip_name);
                    CREATE TABLE labels(id INTEGER, scientific_name, label_type_id, taxonomic_class_id);
                    CREATE TABLE label_types(id INTEGER, name);
                    CREATE TABLE taxonomic_classes(id INTEGER, name);
                    INSERT INTO labels VALUES(1,'Turdus migratorius',1,1);
                    INSERT INTO label_types VALUES(1,'species');
                    INSERT INTO taxonomic_classes VALUES(1,'Aves');
                    """)
                    db.executemany("INSERT INTO detections VALUES(?,1,?,?,?)", [
                        (1, int(now.timestamp()), score, "call.wav"), (2, int(now.timestamp())-86400, .99, None)])
            def merged(view, **params):
                return activity.combined(view, [activity.report(k, view, params, now) for k in ("a", "b")])
            day = merged("day")
            self.assertEqual({r[3] for r in day["rows"]}, {"a/1", "b/1"})
            register = merged("register", **{"from":"2026-12-02", "to":"2026-12-02"})
            self.assertEqual(register["total"], 4)
            bird, stats = register["entries"][0]
            self.assertEqual((stats["count"], stats["recorded"], stats["maxConfidence"]), (2, 2, .85))
            self.assertEqual([c["id"] for c in merged("calls", species=bird)["calls"]], ["b/1", "a/1"])
            with patch.object(matches, "BASE", Path(temp).resolve()):
                roots = {k: activity.root_for(k) for k in ("a", "b")}
                with sqlite3.connect(roots["a"] / "observations.db") as db:
                    db.execute("UPDATE detections SET detected_at=detected_at-5 WHERE id=1")
                    db.execute("INSERT INTO detections VALUES(3,1,?,?,NULL)", (int(now.timestamp())-6, .7))
                matches.refresh(roots)
                store = matches.store_path()
                self.assertEqual(store, roots["a"] / "observations.db")
                def dedup(view, **params):
                    return activity.combined(view, [activity.report(k, view, params, now, store) for k in roots])
                day = dedup("day")
                self.assertEqual({r[3] for r in day["rows"]}, {"b/1", "a/3"})
                self.assertEqual(dedup("register")["total"], 3)
                self.assertEqual([r["id"] for r in dedup("calls", species=bird)["calls"]], ["b/1"])
                register = activity.query(["a", "b"], "register", {"from":"2026-12-02", "to":"2026-12-02"})
                self.assertEqual(register["microphones"], {"a":[2,1], "b":[1,1]})
                self.assertEqual(register["entries"][0][1]["count"], 2)
                with patch.object(activity, "datetime", wraps=datetime) as clock:
                    clock.now.return_value = now
                    yesterday = activity.query(["a", "b"], "day", {"date": "2026-12-01"})
                self.assertEqual(len(yesterday["rows"]), 1)
                self.assertEqual(yesterday["rows"][0][3], "a/2")
                self.assertEqual(yesterday["alsoHeard"], [["b", bird, 14 * 3600]])
                # A saved index may still contain an input removed from configuration.
                # It must not break the register or leak that input into day metadata.
                with sqlite3.connect(store) as index:
                    index.execute("INSERT INTO atlas_match_members VALUES('removed',99,'removed/98',?,'Old bird',.8,0)",
                                  (int(now.timestamp()),))
                self.assertEqual(activity.query(["a", "b"], "register", {})["microphones"], {"a":[3,1], "b":[2,1]})
                with patch.object(activity, "datetime", wraps=datetime) as clock:
                    clock.now.return_value = now
                    self.assertTrue(all(row[0] in ("a", "b") for row in activity.query(["a", "b"], "day", {})["alsoHeard"]))
                # No time matching while viewing a single mic or when history is read after unplugging.
                with patch.object(matches, "add", side_effect=AssertionError("unexpected matching")):
                    matches.refresh({"a": roots["a"]})
                    matches.refresh(roots)
                    self.assertEqual(activity.report("a", "register", {}, now)["total"], 3)
                    self.assertEqual(dedup("register")["total"], 3)
                # A new sighting on the same microphone cannot join its previous match.
                with sqlite3.connect(roots["b"] / "observations.db") as db:
                    db.execute("INSERT INTO detections VALUES(3,1,?,?,NULL)", (int(now.timestamp()) + 5, .91))
                matches.refresh(roots)
                self.assertEqual(dedup("register")["total"], 4)
            missing = activity.report("offline", "day", {}, now)
            self.assertEqual(missing["state"], "waiting")
            self.assertFalse((Path(temp) / "offline").exists())

    def test_groups_cannot_chain_across_ten_seconds_or_cross_species(self):
        from contextlib import ExitStack, closing
        with tempfile.TemporaryDirectory() as tmp, patch.object(matches, "BASE", Path(tmp).resolve()), ExitStack() as stack:
            roots = {k: Path(tmp).resolve() / k / "data" for k in ("a", "b", "c")}
            for mic, root in roots.items():
                root.mkdir(parents=True)
                db = stack.enter_context(closing(sqlite3.connect(root / "observations.db")))
                db.executescript("""
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE detections(id INTEGER PRIMARY KEY,label_id,detected_at,confidence,clip_name);
                    CREATE TABLE labels(id,scientific_name,label_type_id,taxonomic_class_id);
                    CREATE TABLE label_types(id,name); CREATE TABLE taxonomic_classes(id,name);
                    INSERT INTO label_types VALUES(1,'species'); INSERT INTO taxonomic_classes VALUES(1,'Aves');
                    INSERT INTO labels VALUES(1,'Robin',1,1),(2,'Hawk',1,1);
                """)
                events = {"a":[(1,1,100,.7),(2,2,110,.9)], "b":[(1,1,105,.8)], "c":[(1,1,110,.85)]}[mic]
                db.executemany("INSERT INTO detections VALUES(?,?,?,?,NULL)", events)
                db.commit()
            matches.refresh(roots)
            with closing(matches.connect(matches.store_path(), "ro")) as index:
                self.assertEqual(index.execute("SELECT count(*) FROM atlas_match_members WHERE winner=0").fetchone()[0], 1)
                self.assertEqual(index.execute("SELECT count(*) FROM atlas_match_members WHERE species='Hawk'").fetchone()[0], 0)
            # A re-read is incremental and never creates a third analysis database.
            with patch.object(matches, "add", side_effect=AssertionError("unnecessary rematch")):
                matches.refresh(roots)
            self.assertEqual(len(list(Path(tmp).rglob("*.db"))), 3)

    def test_worker_lifecycle(self):
        class Process:
            def poll(self):
                return None
        def start(ident, device, profile):
            inputs.workers[ident] = {"process": Process(), "device": device and device["selector"]}
        config = {"primary": {"enabled": True}, "usb": {"enabled": False}}
        devices = {"usb": {"selector": ":2,0"}, "unused": {"selector": ":0,0"}}
        with patch.object(inputs, "workers", {}), patch.object(inputs, "start_worker", side_effect=start) as create, \
                patch.object(inputs, "stop_worker", side_effect=lambda key: inputs.workers.pop(key)):
            inputs.reconcile(config, devices, {}, {})
            inputs.reconcile(config, devices, {}, {})
            create.assert_called_once_with("primary", None, {})
            config["usb"]["enabled"] = True
            inputs.reconcile(config, devices, {}, {})
            self.assertEqual(set(inputs.workers), {"primary", "usb"})
            inputs.reconcile(config, devices, {"usb": True}, {})
            self.assertEqual(set(inputs.workers), {"primary"})
            inputs.reconcile(config, devices, {}, {})
            config["primary"]["enabled"] = False
            inputs.reconcile(config, devices, {}, {})
            self.assertEqual(set(inputs.workers), {"usb"})
            inputs.reconcile(config, {}, {}, {})
            self.assertEqual(inputs.workers, {})


if __name__ == "__main__":
    unittest.main()
