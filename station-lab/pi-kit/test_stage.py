"""A fresh native kit must carry the modules used by its settings API."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import stage


class NativeKitPackageTests(unittest.TestCase):
    def test_native_kit_includes_and_checksums_station_mode_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lab, repo, build = root / "lab", root / "repo", root / "build"
            build.mkdir()
            binary = build / "birdnet-go"
            binary.write_bytes(b"checked recorder fixture")
            (build / "build.json").write_text(json.dumps({"binaries":{"birdnet-go":stage.digest(binary)},"onnxruntime":"test"}))
            for name in (stage.DATA / "BirdNET_INT8_ARM.onnx", stage.DATA / "BirdNET_MData_V2.onnx", stage.LABELS,
                         Path("LICENSE"), Path("LICENSES.md")):
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"checked fixture")
            library = lab / ".cache/linux-arm64/ort-test/libonnxruntime.so.test"
            library.parent.mkdir(parents=True)
            library.write_bytes(b"checked library fixture")
            archive = lab / ".cache/linux-arm64/ort-test.download/microsoft.ml.onnxruntime.test.nupkg"
            archive.parent.mkdir(parents=True)
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("LICENSE", "runtime license")
                bundle.writestr("ThirdPartyNotices.txt", "runtime notices")
            pins = repo / "scripts/onnxruntime-pins.sha256"
            pins.parent.mkdir()
            pins.write_text(stage.digest(library) + "  test/linux-arm64/" + library.name + "\n" +
                            stage.digest(archive) + "  " + archive.name + "\n")
            for source in ("field-guide/assets/mast.css", *["activity-mockup/" + name for name in
                            ("detector.html", "settings.html", "status.html", "station.css", "detector-birds.json")]):
                path = root / source
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")
            lab.mkdir(exist_ok=True)
            (lab / "pi_baseline.py").write_text("# fixture\n")
            destination = root / "kit"
            with patch.object(stage, "LAB", lab), patch.object(stage, "REPO", repo), patch.object(stage, "fixtures"):
                stage.stage("linux-arm64", destination, "unused-ffmpeg", build)
            module = destination / "station_mode.py"
            self.assertEqual(module.read_bytes(), (stage.HERE / "station_mode.py").read_bytes())
            records = {name: digest for digest, name in
                       (line.split("  ", 1) for line in (destination / "SHA256SUMS").read_text().splitlines())}
            self.assertEqual(records["station_mode.py"], stage.digest(module))
            presence = destination / "portal_presence.py"
            self.assertEqual(presence.read_bytes(), (stage.HERE / "portal_presence.py").read_bytes())
            self.assertEqual(records["portal_presence.py"], stage.digest(presence))
            self.assertEqual(records["codec-zero/codec_zero.py"], stage.digest(destination / "codec-zero/codec_zero.py"))


if __name__ == "__main__":
    unittest.main()
