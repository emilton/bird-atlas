"""Keep embedded activity independent of the full hub's microphone controller."""
import importlib.util
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pi_site_package", HERE / "package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class EmbeddedModeTests(unittest.TestCase):
    def test_clip_player_is_lightweight_in_both_modes(self):
        assets = {"activity.css": b"shared styles", "clip.css": b"player styles", "clip.js": b"player script"}
        for embedded in (True, False):
            page = package.clip_page(assets, embedded=embedded)
            self.assertIn('data-atlas="atlas/"', page)
            self.assertEqual('data-embedded' in page, embedded)
            self.assertNotIn('data-microphones', page)
            self.assertNotIn('data-public-origin', page)
            self.assertNotIn('data-station-mode-support', page)
            self.assertIn('href="index.html#station/day"', page)
            self.assertIn('href="atlas/index.html"', page)
            for name, content in assets.items():
                self.assertIn(name + '?v=' + sha256(content).hexdigest()[:16], page)
            for script in ('activity.js', 'station-feed.js', 'booper.js'):
                self.assertNotIn('src="' + script, page)

    def test_embedded_page_has_no_microphone_picker(self):
        page = package.station_home(package.DASHBOARD, {}, embedded=True)
        self.assertIn('<body data-embedded data-source="station"', page)
        self.assertIn('<label class="station" hidden>', page)
        self.assertNotIn("data-microphones", page)
        full = package.station_home(package.DASHBOARD, {}, embedded=False)
        self.assertNotIn("data-embedded", full)
        self.assertIn('<label class="station">', full)

    @unittest.skipUnless(shutil.which("node"), "Node is needed to exercise the shared dashboard")
    def test_added_hub_inputs_do_not_change_embedded_requests(self):
        script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
(async () => {
  for (const embedded of [true,false]) {
    let requested;
    const context = vm.createContext({
      document: {body: {hasAttribute: name => embedded && name === 'data-embedded'}},
      window: {birdAtlasMicrophones: {basePath: () => {
        if (embedded) throw Error('hub camera must be ignored');
        return '/api/microphones/camera/';
      }}},
      location: {origin:'http://birdatlas.local'}, URL, AbortSignal,
      fetch: async url => {requested=String(url); return {ok:true,json:async()=>({state:'ready'})}}
    });
    vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
    await vm.runInContext('stationQuery("day")',context);
    assert.equal(requested,'http://birdatlas.local' + (embedded ? '/api/activity/day' : '/api/microphones/camera/day'));
  }
})();
"""
        subprocess.run(["node", "-e", script, str(HERE / "station-feed.js")], check=True)


if __name__ == "__main__":
    unittest.main()
