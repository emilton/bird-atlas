"""Create this device's stable hotspot credentials and printable label."""
import json
import os
from pathlib import Path
import secrets
import string
import sys

import qrcode
from PIL import Image, ImageDraw, ImageFont

DATA = Path("/var/lib/bird-atlas-wifi")
PRIVATE = DATA / "device.json"


def label():
    DATA.mkdir(mode=0o700, exist_ok=True)
    if not PRIVATE.exists():
        alphabet = string.ascii_letters + string.digits
        keys = {"password": "".join(secrets.choice(alphabet) for _ in range(20)),
                "owner": secrets.token_hex(6)}
        with PRIVATE.with_suffix(".new").open("w") as out:
            os.chmod(out.name, 0o600)
            json.dump(keys, out)
        PRIVATE.with_suffix(".new").replace(PRIVATE)
    keys = json.loads(PRIVATE.read_text())
    code = qrcode.QRCode(box_size=10, border=4)
    code.add_data(f"WIFI:T:WPA;S:BirdAtlas;P:{keys['password']};;")
    code.make()
    qr = code.make_image().convert("RGB")
    width = max(620, qr.width + 50)
    canvas = Image.new("RGB", (width, qr.height + 236), "white")
    draw = ImageDraw.Draw(canvas)
    def line(y, txt, size):
        draw.text((width//2, y), txt, font=ImageFont.load_default(size=size), fill="black", anchor="mt")
    line(14, "Bird Atlas Wi-Fi setup", 35)
    line(65, "Scan to join BirdAtlas", 25)
    canvas.paste(qr, ((width-qr.width)//2, 92))
    y = qr.height+96
    line(y, "http://birdatlas.local", 29)
    line(y+42, "Hotspot password  " + keys["password"], 21)
    line(y+76, "Device setup code  " + keys["owner"], 21)
    canvas.save(DATA / "setup.png")


if __name__ == "__main__":
    label()
