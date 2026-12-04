"""Package a focused listening-game loading update from an installed release."""
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import tarfile

from dashboard_release import MANIFEST, REVISION, release_manifest, validate_release

ROOT = Path(__file__).resolve().parents[2]


def update_installed(root):
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    expected = previous["editions"]["private"]
    pages = {name: REVISION.sub(b"", (root / "site" / name).read_bytes())
             if name.endswith(".html") else (root / "site" / name).read_bytes()
             for name in expected}
    source = (ROOT / "activity-mockup/booper.js").read_text()
    factory = source[source.index("function createBooper("):].rstrip()
    script, count = re.subn(r"^function createBooper\(atlasRoot\) \{.*?^\}", lambda _: factory,
                            pages["activity.js"].decode(), flags=re.M | re.S)
    if count != 1:
        raise ValueError("Expected one installed listening game")
    pages["activity.js"] = script.encode()
    image = "assets/booper-woodland.png"
    preload = ('<link rel="preload" as="image" href="' + image + '?v=' + expected[image][:16] +
               '" fetchpriority="high" data-calling-background>')
    warmup = re.search(r'<script data-calling-warmup>.*?</script>',
                       (ROOT / "activity-mockup/index.html").read_text(), re.S)
    if not warmup:
        raise ValueError("The game warmup script is missing")
    home = re.sub(r'<link\b[^>]*\bdata-calling-background[^>]*>\s*', '', pages["index.html"].decode())
    home = re.sub(r'<script data-calling-warmup>.*?</script>\s*', '', home, flags=re.S)
    pages["index.html"] = home.replace('</title>', '</title>' + preload + warmup[0], 1).encode()
    old_script = ('activity.js?v=' + expected['activity.js'][:16]).encode()
    new_script = ('activity.js?v=' + sha256(pages['activity.js']).hexdigest()[:16]).encode()
    for name in pages:
        if name.endswith('.html'):
            pages[name] = pages[name].replace(old_script, new_script)
    files = {"private": pages, "public": dict(pages)}
    return files, release_manifest(files)


def build(output, installed_release):
    files, manifest = update_installed(installed_release)
    with tarfile.open(output, "w:gz") as tar:
        contents = {"site/" + name: data for name, data in files["private"].items()}
        contents[MANIFEST] = (json.dumps(manifest, indent=2) + "\n").encode()
        for name, data in contents.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(data), 0o644
            tar.addfile(entry, io.BytesIO(data))
        for path in sorted(installed_release.iterdir()):
            if path.is_file() and path.name not in {MANIFEST, "private.conf", "public.conf"}:
                tar.add(path, arcname=path.name)
    print(output)
