"""Build an offline add-on for the Pi's installed atlas and peripheral kit."""
from hashlib import sha256
from pathlib import Path
import io
import sys
import tarfile

here = Path(__file__).resolve().parent
out = here.parents[2] / "output/bird-atlas-wifi-arm64.tar.gz"
files = {p.name:p for p in here.iterdir() if p.suffix in {".py",".sh",".js",".html",".socket",".service"} and p.name not in {"package.py"} and not p.name.startswith("test_")}
for name in ("dbus","qrcode"):
    p, = Path(sys.argv[1]).glob("python3-"+name+"_*.deb")
    files["debs/"+p.name]=p
with tarfile.open(out,"w:gz") as tar:
    listing = ""
    for name,p in sorted(files.items()):
        tar.add(p,arcname="bird-atlas-wifi/"+name)
        listing += f"{sha256(p.read_bytes()).hexdigest()}  {name}\n"
    data=listing.encode(); member=tarfile.TarInfo("bird-atlas-wifi/SHA256SUMS"); member.size=len(data)
    tar.addfile(member,io.BytesIO(data))
out.with_suffix(".gz.sha256").write_text(f"{sha256(out.read_bytes()).hexdigest()}  {out.name}\n")
