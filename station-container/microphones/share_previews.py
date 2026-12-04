"""Declare share photographs without changing or duplicating the guide images."""
from hashlib import sha256
from html import escape, unescape
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
START = "<!--bird-atlas-sharing:start-->"
END = "<!--bird-atlas-sharing:end-->"
IMAGE = re.compile(r'<meta property="og:image" content="([^"]+)" data-bird-atlas-share-image(?: data-bird-atlas-default-image="[^"]+")?>')


def add_previews(pages, species, origin=None):
    icon = (origin or "") + "/assets/norcar.png?v=" + sha256(pages["assets/norcar.png"]).hexdigest()[:16]
    script = (HERE / "share-preview.js").read_text()
    for name, content in list(pages.items()):
        if not name.endswith(".html"):
            continue
        page = re.sub(re.escape(START) + r".*?" + re.escape(END), "", content.decode(), flags=re.S)
        title = unescape(re.search(r"<title>(.*?)</title>", page, re.S)[1]).removesuffix(" · Bird Atlas")
        photo = (species.get(Path(name).stem) or {}).get("photo") if name.startswith("atlas/species/") else None
        image = (origin or "") + "/atlas/" + photo if photo and "atlas/" + photo in pages else icon
        tags = (START + '<meta property="og:site_name" content="Bird Atlas">'
                '<meta property="og:type" content="website">'
                '<meta property="og:title" content="' + escape(title, quote=True) + '">'
                '<meta property="og:image" content="' + escape(image, quote=True) + '" data-bird-atlas-share-image'
                ' data-bird-atlas-default-image="' + escape(icon, quote=True) + '">')
        if name in {"index.html", "clip.html"}:
            tags += '<script data-bird-atlas-share-preview>' + script + '</script>'
        pages[name] = page.replace("</head>", tags + END + "</head>").encode()


def preview_filter(site, page):
    """Let Safari's copied URL select only an existing bundled photograph."""
    match = IMAGE.search(page.decode())
    if not match:
        return ""
    image = unescape(match[1])
    if not re.fullmatch(r'(?:https://[A-Za-z0-9.:-]+)?/assets/norcar\.png\?v=[a-f0-9]{16}', image):
        raise ValueError("Unexpected default share image")
    origin = image.split("/assets/", 1)[0]
    tag = match[0]
    replacement = tag.replace(match[1], "$bird_atlas_preview", 1)
    return (f"set $bird_atlas_preview '{image}'; "
            "set $bird_atlas_photo ''; "
            'if ($arg_bird ~ "^[a-z0-9]+-[a-f0-9]{16}$") { set $bird_atlas_photo $arg_bird; } '
            f'if (-f {site}/atlas/species/images/$bird_atlas_photo.jpg) {{ '
            f"set $bird_atlas_preview '{origin}/atlas/species/images/$bird_atlas_photo.jpg'; }} "
            f"sub_filter '{tag}' '{replacement}'; sub_filter_once on; ")
