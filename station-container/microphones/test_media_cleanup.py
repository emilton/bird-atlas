from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dashboard_release as release
import media_cleanup


class MediaCleanup(unittest.TestCase):
    def pages(self):
        return {"atlas/articles.json": json.dumps({"species": {"norcar": {
                    "photo": "species/images/norcar-0123456789abcdef.jpg"}}}).encode(),
                "atlas/species/images/norcar.jpg": b"legacy",
                "atlas/species/images/norcar-0123456789abcdef.jpg": b"current photo",
                "atlas/species/images/norcarrange-0123456789abcdef.jpg": b"current map",
                "activity.js": b'setBirdPortrait(image, bird.guide, "atlas/");'}

    def test_removes_only_unused_legacy_aliases_and_keeps_current_media_byte_for_byte(self):
        pages = self.pages()
        original = dict(pages)
        self.assertEqual(release.remove_legacy_thumbnails(pages), ["atlas/species/images/norcar.jpg"])
        self.assertEqual(pages, {name: value for name, value in original.items() if name != "atlas/species/images/norcar.jpg"})
        self.assertEqual(release.remove_legacy_thumbnails(pages), [])

    def test_an_actual_legacy_consumer_stops_cleanup_before_any_deletion(self):
        for consumer in (b'<img src="images/norcar.jpg">',
                         b'photo.src = atlas + "species/images/" + encodeURIComponent(bird.guide) + ".jpg";',
                         b'photo.src=atlas+"species/images/"+bird.guide+".jpg";',
                         b"photo.src = 'images/' + encodeURIComponent( bird.guide ) + '.jpg';",
                         b'photo.src = `${atlas}species/images/${bird.guide}.jpg`;'):
            pages = self.pages()
            pages["activity.js"] = consumer
            original = dict(pages)
            with self.assertRaisesRegex(ValueError, "Legacy thumbnail"):
                release.remove_legacy_thumbnails(pages)
            self.assertEqual(original, pages)

    def test_hash_token_preview_construction_is_not_confused_with_a_legacy_code_alias(self):
        pages = self.pages()
        pages["index.html"] = b'preview.pathname = "/atlas/species/images/" + bird + ".jpg";'
        self.assertEqual(release.remove_legacy_thumbnails(pages), ["atlas/species/images/norcar.jpg"])

    def test_cleanup_bundle_preserves_a_pre_preview_and_pre_retention_installer(self):
        # An older verified installation has no share_previews or retention
        # helper. Its own installer must remain self-contained after cleanup.
        installer = '''from pathlib import Path

def files(manifest):
    return sorted([*(p for p in (HERE / "site").rglob("*") if p.is_file())])

def static_locations(prefix, site, files):
    lines = []
    return "\\n".join(lines) + "\\n"
'''
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "installed"
            root.mkdir()
            pages = self.pages()
            pages.update({"activity.css": b"style", "station-feed.js": b"feed",
                          "atlas/settings.html": b"<head></head>", "atlas/status.html": b"<head></head>"})
            tags = ''.join('<script src="' + name + '?v=' + sha256(pages[name]).hexdigest()[:16] + '"></script>'
                           for name in ("activity.js", "activity.css", "station-feed.js"))
            pages["index.html"] = ('<head>' + tags + '</head>').encode()
            pair = {"private": pages, "public": dict(pages)}
            with patch.object(release, "remove_legacy_thumbnails", return_value=[]):
                manifest = release.release_manifest(pair)
            for name, data in pair["private"].items():
                path = root / "site" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            (root / release.MANIFEST).write_text(json.dumps(manifest))
            (root / "install.py").write_text(installer)
            (root / "server.py").write_bytes(b"original backend preserved")
            archive = Path(temp) / "cleanup.tar.gz"
            with redirect_stdout(io.StringIO()):
                media_cleanup.build(archive, root)
            with tarfile.open(archive) as bundle:
                names = bundle.getnames()
                self.assertNotIn("share_previews.py", names)
                self.assertNotIn("release_retention.py", names)
                self.assertEqual(bundle.extractfile("server.py").read(), b"original backend preserved")
                updated = bundle.extractfile("install.py").read()
                packaged_manifest = json.load(bundle.extractfile(release.MANIFEST))
                namespace = {"HERE": root}
                exec(compile(updated, "packaged install.py", "exec"), namespace)
                copied = namespace["files"](packaged_manifest)
                self.assertNotIn(root / "site/atlas/species/images/norcar.jpg", copied)
                self.assertIn(root / "site/atlas/species/images/norcar-0123456789abcdef.jpg", copied)
                self.assertIn("return 404", namespace["static_locations"]("/birds/", root / "site", packaged_manifest["editions"]["private"]))

    def test_every_future_manifest_excludes_unused_legacy_thumbnails(self):
        pages = self.pages()
        pages["index.html"] = b"<head></head>"
        files = {"private": pages, "public": dict(pages)}
        manifest = release.release_manifest(files)
        for edition in files:
            self.assertNotIn("atlas/species/images/norcar.jpg", files[edition])
            self.assertNotIn("atlas/species/images/norcar.jpg", manifest["editions"][edition])

if __name__ == "__main__":
    unittest.main()
