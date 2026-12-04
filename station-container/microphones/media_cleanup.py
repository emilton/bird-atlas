"""Remove unused thumbnails while preserving the verified installed website."""
import io
import json
from pathlib import Path
import re
import tarfile

from dashboard_release import MANIFEST, REVISION, release_manifest, remove_legacy_thumbnails, validate_release

HERE = Path(__file__).resolve().parent


def installer_with_media_rules(installer):
    """Keep current runtime rules; change only publication of static assets."""
    old = '*(p for p in (HERE / "site").rglob("*") if p.is_file())'
    new = '*(HERE / "site" / name for name in manifest["editions"]["private"])'
    if old in installer:
        if installer.count(old) != 1:
            raise ValueError("Review the installed asset-copying rules")
        installer = installer.replace(old, new)
    elif new not in installer:
        raise ValueError("Review the installed asset-copying rules")
    fallback = ('    if any(name.startswith("atlas/species/images/") for name in files):\n'
                '        lines.append(f\'location ^~ {prefix}atlas/species/images/ {{ return 404; }}\')\n')
    end = '    return "\\n".join(lines) + "\\n"'
    if fallback not in installer:
        if installer.count(end) != 1:
            raise ValueError("Review the installed static image routes")
        installer = installer.replace(end, fallback + end)
    return installer.encode()


def update_installed(root):
    previous = validate_release(root)
    if previous["schema"] != 2:
        raise ValueError("A single-site installed release is required")
    pages = {name: REVISION.sub(b"", (root / "site" / name).read_bytes())
             if name.endswith(".html") else (root / "site" / name).read_bytes()
             for name in previous["editions"]["private"]}
    # An older staging copy may also have left aliases outside its manifest.
    for code in json.loads(pages["atlas/articles.json"])["species"]:
        name = "atlas/species/images/" + code + ".jpg"
        path = root / "site" / name
        if name not in pages and path.is_file():
            pages[name] = path.read_bytes()
    removed = remove_legacy_thumbnails(pages)
    about = "atlas/about.html"
    if about in pages:
        text = pages[about].decode()
        text = re.sub(r'The compact regional photo-pack thumbnails supplied through <a[^>]+>AviCommons</a> '
                      r'remain available for dashboard compatibility\.',
                      'Activity, shared clips and the guide reuse the same 640-pixel photograph; '
                      'the browser crops it for each view. Full-resolution photographs open at their credited online sources.', text)
        pages[about] = text.encode()
    files = {"private": pages, "public": dict(pages)}
    manifest = release_manifest(files)
    print("Removed " + str(len(removed)) + " unused legacy thumbnails", flush=True)
    return files, manifest


def build(output, installed_release):
    files, manifest = update_installed(installed_release)
    with tarfile.open(output, "w:gz") as archive:
        contents = {"site/" + name: data for name, data in files["private"].items()}
        contents[MANIFEST] = (json.dumps(manifest, indent=2) + "\n").encode()
        for name, data in contents.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(data), 0o644
            archive.addfile(entry, io.BytesIO(data))
        for path in sorted(installed_release.iterdir()):
            if path.is_file() and path.name not in {MANIFEST, "private.conf", "public.conf", "install.py", "dashboard_release.py"}:
                archive.add(path, arcname=path.name)
        data = installer_with_media_rules((installed_release / "install.py").read_text())
        entry = tarfile.TarInfo("install.py")
        entry.size, entry.mode = len(data), 0o644
        archive.addfile(entry, io.BytesIO(data))
        archive.add(HERE / "dashboard_release.py", arcname="dashboard_release.py")
    print(output)
