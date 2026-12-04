"""Check focused game publication and matching background preload URLs."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import calling_loading
import dashboard_release as release

spec = importlib.util.spec_from_file_location('calling_package', HERE / 'package.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class CallingLoadingTests(unittest.TestCase):
    def test_full_build_preloads_the_exact_version_used_by_the_game(self):
        files, manifest = builder.dashboard_pair({})
        name = 'assets/booper-woodland.png'
        version = manifest['editions']['private'][name][:16].encode()
        url = (name + '?v=').encode() + version
        self.assertIn(b'href="' + url + b'" fetchpriority="high" data-calling-background', files['private']['index.html'])
        self.assertIn(b'url("' + url + b'")', files['private']['activity.css'])

    def test_update_preserves_other_installed_code_media_and_backend(self):
        files, _ = builder.dashboard_pair({})
        files = deepcopy(files)
        for pages in files.values():
            for name in pages:
                if name.endswith('.html'):
                    pages[name] = release.REVISION.sub(b'', pages[name])
            pages['index.html'] = re.sub(rb'<link\b[^>]*data-calling-background[^>]*>', b'', pages['index.html'])
            old_hash = sha256(pages['activity.js']).hexdigest()[:16].encode()
            pages['activity.js'] += b'\n/* unrelated installed behavior */'
            new_hash = sha256(pages['activity.js']).hexdigest()[:16].encode()
            for name in pages:
                if name.endswith('.html'):
                    pages[name] = pages[name].replace(b'activity.js?v=' + old_hash, b'activity.js?v=' + new_hash)
        manifest = release.release_manifest(files)
        with tempfile.TemporaryDirectory() as temp:
            root, ready = Path(temp) / 'installed', Path(temp) / 'ready'
            root.mkdir()
            for name, data in files['private'].items():
                path = root / 'site' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            (root / release.MANIFEST).write_text(json.dumps(manifest))
            (root / 'install.py').write_bytes(b'# keep the installed installer\n')
            output = Path(temp) / 'calling.tar.gz'
            calling_loading.build(output, root)
            with tarfile.open(output) as archive:
                archive.extractall(ready)
            updated = release.validate_release(ready)
            self.assertEqual((ready / 'install.py').read_bytes(), (root / 'install.py').read_bytes())
            self.assertTrue((ready / 'site/activity.js').read_bytes().endswith(b'/* unrelated installed behavior */'))
            for name in ('activity.css', 'station-feed.js', 'atlas/settings.html', 'atlas/status.html'):
                self.assertEqual(release.REVISION.sub(b'', (ready / 'site' / name).read_bytes()),
                                 release.REVISION.sub(b'', files['private'][name]))
            self.assertEqual(updated['editions']['private'], updated['editions']['public'])
            self.assertEqual((ready / 'site/index.html').read_text().count('data-calling-background'), 1)
            self.assertEqual((ready / 'site/index.html').read_text().count('data-calling-warmup'), 1)
            self.assertIn('function playFeedback(correct)', (ready / 'site/activity.js').read_text())


if __name__ == '__main__':
    unittest.main()
