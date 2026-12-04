from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from share_previews import add_previews, preview_filter


class SharePreviews(unittest.TestCase):
    def test_pages_declare_their_photos_and_preserve_every_image_byte(self):
        photo = "species/images/grhowl-0123456789abcdef.jpg"
        pages = {"index.html": "<html><head><title>Activity &amp; calls · Bird Atlas</title></head><body></body></html>".encode(),
                 "clip.html": "<head><title>Recording · Bird Atlas</title></head>".encode(),
                 "atlas/settings.html": "<head><title>Settings · Bird Atlas</title></head>".encode(),
                 "atlas/species/grhowl.html": "<head><title>Great Horned Owl · Bird Atlas</title></head>".encode(),
                 "assets/norcar.png": b"cardinal", "atlas/" + photo: b"original photo bytes"}
        images = {key: value for key, value in pages.items() if key.endswith((".jpg", ".png"))}
        species = {"grhowl": {"photo": photo}}
        add_previews(pages, species, "https://station.example")
        self.assertEqual(images, {key: pages[key] for key in images})
        icon = 'https://station.example/assets/norcar.png?v=' + sha256(b"cardinal").hexdigest()[:16]
        self.assertIn(('content="' + icon + '" data-bird-atlas-share-image').encode(), pages["index.html"])
        self.assertIn(b'content="https://station.example/atlas/species/images/grhowl-0123456789abcdef.jpg"', pages["atlas/species/grhowl.html"])
        self.assertIn(b'content="Activity &amp; calls"', pages["index.html"])
        self.assertIn(b'data-bird-atlas-share-preview', pages["clip.html"])
        self.assertNotIn(b'data-bird-atlas-share-preview', pages["atlas/settings.html"])
        before = dict(pages)
        add_previews(pages, species, "https://station.example")
        self.assertEqual(before, pages)

    def test_gateway_requires_a_safe_token_and_a_real_bundled_file(self):
        page = b'<meta property="og:image" content="https://station.example/assets/norcar.png?v=0123456789abcdef" data-bird-atlas-share-image>'
        rules = preview_filter(Path("/release/site"), page)
        self.assertIn('"^[a-z0-9]+-[a-f0-9]{16}$"', rules)
        self.assertIn('if (-f /release/site/atlas/species/images/$bird_atlas_photo.jpg)', rules)
        self.assertIn("sub_filter '", rules)
        self.assertIn("https://station.example/atlas/species/images/$bird_atlas_photo.jpg", rules)
        self.assertEqual(preview_filter(Path("/release/site"), b"legacy rollback page"), "")
        with self.assertRaises(ValueError):
            preview_filter(Path("/release/site"), page.replace(b"https://station.example", b"https://station.example/$injected"))


if __name__ == "__main__":
    unittest.main()
