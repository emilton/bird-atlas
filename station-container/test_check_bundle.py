"""Regression tests for private data in the serialized station installer."""
from io import BytesIO
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from check_bundle import PREFIX, ROOT, check_bundle, check_site


class BundlePrivacyTests(unittest.TestCase):
    def check_rejected(self, filename, data, reason, markers=(), **header):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "station.tar"
            with tarfile.open(path, "w") as archive:
                info = tarfile.TarInfo(PREFIX + filename)
                for key, value in header.items():
                    setattr(info, key, value)
                info.size = len(data)
                archive.addfile(info, BytesIO(data))
            with self.assertRaisesRegex(ValueError, reason):
                check_bundle(path, markers)

    def website(self, name, data):
        stream = BytesIO()
        with ZipFile(stream, "w", ZIP_DEFLATED) as site:
            site.writestr("__main__.py", b"")
            site.writestr(name, data)
        return stream.getvalue()

    def test_checks_each_ownership_field(self):
        for field, value in [("uid", 42), ("gid", 42), ("uname", "sample-owner"), ("gname", "sample-group")]:
            with self.subTest(field=field):
                self.check_rejected("README.md", b"", "ownership", **{field: value})

    def test_extra_owner_metadata(self):
        self.check_rejected("README.md", b"", "tar metadata", pax_headers={"comment": "sample-owner"})

    def test_local_compose_override(self):
        self.check_rejected("compose.override.yaml", b"", "unexpected installer member")

    def test_nested_camera_input(self):
        site = self.website("site/assets/camera-url", b"")
        self.check_rejected("site.pyz", site, "unexpected website file")

    def test_recording_replaced_under_approved_name(self):
        site = self.website("site/atlas/species/audio/acafly.mp3", b"synthetic audio")
        self.check_rejected("site.pyz", site, "differs from its credited source")

    def test_current_station_mode_and_playback_modules_are_allowed(self):
        for name in ("station_mode.py", "playback.py", "portal_presence.py", "portal_priority.py", "bird-atlas-portal-priority@.service"):
            with self.subTest(name=name):
                check_site(BytesIO(self.website(name, b"")), {}, ())

    def test_standalone_clip_assets_are_allowed_but_unlisted_files_are_not(self):
        for name in ("site/clip.html", "site/clip.js", "site/clip.css", "site/portal-presence.js"):
            with self.subTest(name=name):
                check_site(BytesIO(self.website(name, b"")), {}, ())
        with self.assertRaisesRegex(ValueError, "unexpected website file"):
            check_site(BytesIO(self.website("site/clip-private.json", b"")), {}, ())

    def test_current_guide_portrait_helper_is_allowed_but_other_helpers_are_not(self):
        check_site(BytesIO(self.website("site/atlas/preview-portraits.js", b"const birdAtlasPortraits = {};")), {}, ())
        with self.assertRaisesRegex(ValueError, "unexpected website file"):
            check_site(BytesIO(self.website("site/atlas/preview-portraits-private.js", b"private fixture")), {}, ())

    def test_catalogued_wiki_spectrogram_is_allowed_and_checked(self):
        record = json.loads((ROOT / "field-guide/data/spectrograms.json").read_text())["norcar"]
        name = "site/atlas/species/" + record["path"]
        image = (ROOT / "field-guide/media" / record["path"]).read_bytes()
        check_site(BytesIO(self.website(name, image)), {"norcar": {}}, ())
        with self.assertRaisesRegex(ValueError, "spectrogram differs"):
            check_site(BytesIO(self.website(name, b"replaced image")), {"norcar": {}}, ())

    def test_unknown_spectrogram_paths_remain_rejected(self):
        name = "site/atlas/species/spectrograms/norcar-0000000000000000-v1.png"
        self.check_rejected("site.pyz", self.website(name, b""), "unexpected website file")

    def test_legacy_thumbnail_is_no_longer_an_allowed_website_asset(self):
        name = "site/atlas/species/images/norcar.jpg"
        with self.assertRaisesRegex(ValueError, "unexpected website file"):
            check_site(BytesIO(self.website(name, b"legacy thumbnail")), {"norcar": {}}, ())

    def test_catalogued_photo_bytes_must_match_the_hash_in_its_approved_filename(self):
        record = json.loads((ROOT / "field-guide/data/article-photos.json").read_text())["norcar"]
        name = "site/atlas/species/images/norcar-" + record["sha256"][:16] + ".jpg"
        image = (ROOT / "field-guide/media/photos/norcar.jpg").read_bytes()
        check_site(BytesIO(self.website(name, image)), {"norcar": {}}, ())
        with self.assertRaisesRegex(ValueError, "photograph differs"):
            check_site(BytesIO(self.website(name, b"stale or replaced photograph")), {"norcar": {}}, ())

    def test_all_current_game_assets_are_accepted_without_allowing_unreviewed_files(self):
        assets = ROOT / "activity-mockup/assets"
        self.assertTrue((assets / "booper-woodland.png").is_file())
        for path in sorted(assets.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            with self.subTest(asset=path.name):
                check_site(BytesIO(self.website("site/assets/" + path.name, path.read_bytes())), {}, ())
        with self.assertRaisesRegex(ValueError, "unexpected website file"):
            check_site(BytesIO(self.website("site/assets/unreviewed-game-image.png", b"private image")), {}, ())

    def test_private_marker_in_ordinary_files(self):
        marker = b"test-station.invalid"
        self.check_rejected("README.md", marker, "private marker", markers=(marker,))
        site = self.website("site/activity.js", b"const host = 'test-station.invalid';")
        self.check_rejected("site.pyz", site, "private marker", markers=(marker,))


if __name__ == "__main__":
    unittest.main()
