"""Packager help must work on a fresh clone without starting a build."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("station_bundle_package", HERE / "package.py")
packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)


class PackageTests(unittest.TestCase):
    def test_help_exits_without_reading_or_building_the_guide(self):
        output = io.StringIO()
        with patch.object(packager, "package") as build, redirect_stdout(output):
            with self.assertRaises(SystemExit) as result:
                packager.main(["--help"])
        self.assertEqual(result.exception.code, 0)
        build.assert_not_called()
        self.assertIn("usage:", output.getvalue())
        self.assertIn("Build order:", output.getvalue())

    def test_missing_generated_guide_reports_the_exact_prerequisite_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(packager, "ROOT", root), patch.object(packager, "OUT", root / "output"), \
                    patch.object(packager.subprocess, "run") as run:
                with self.assertRaises(packager.MissingGuideBuild) as result:
                    packager.prepare_guide()
            run.assert_not_called()
            self.assertIn("python3 -B field-guide/build.py", str(result.exception))
            self.assertIn("python3 -B field-guide/verify.py --archive", str(result.exception))
            self.assertFalse((root / "output").exists())

    def test_prebuilt_archive_does_not_require_an_extracted_dist_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root / "bird-atlas.zip").touch()
            with patch.object(packager, "ROOT", root), patch.object(packager, "OUT", root), \
                    patch.object(packager.subprocess, "run") as run:
                packager.prepare_guide()
            run.assert_not_called()

    def test_existing_guide_is_verified_before_its_archive_is_created(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); guide = root / "field-guide/dist"; guide.mkdir(parents=True)
            for name in ("index.html", "articles.json", "credits.json"): (guide / name).touch()
            with patch.object(packager, "ROOT", root), patch.object(packager, "OUT", root / "output"), \
                    patch.object(packager.subprocess, "run") as run:
                packager.prepare_guide()
            run.assert_called_once_with([sys.executable, "-B", root / "field-guide/verify.py", "--archive"], check=True)

    def test_cli_prerequisite_error_is_concise_and_has_no_traceback(self):
        error = io.StringIO()
        with patch.object(packager, "package", side_effect=packager.MissingGuideBuild("Build the guide first.")), redirect_stderr(error):
            with self.assertRaises(SystemExit) as result:
                packager.main([])
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(error.getvalue(), "Build the guide first.\n")


if __name__ == "__main__":
    unittest.main()
