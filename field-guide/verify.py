"""Validate local article navigation, primary media, credits and a portable ZIP."""
import argparse
import hashlib
import json
import struct
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from build import ATLAS_CSS, ATLAS_JS, DATA, DIST, EMOJI, INDEX_FILES, WORK, load_birds, read


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = set()
        self.links = []
        self.assets = []
        self.media = []
        self.active_link = None
        self.linked_images = []
        self.photo_links = []
        self.styles = []
        self.paragraphs = []
        self.scripts = []
        self.catalog = ""
        self.rows = []
        self.index_icons = []
        self.row_code = None
        self.row_name = ""
        self.search_inputs = 0
        self.region_links = {}
        self.current_region = None
        self.in_heading = False
        self.heading_text = ""
        self.heading_images = []
        self.text_tag = None
        self.in_article = self.in_lead = self.in_refs = self.in_panel = False
        self.in_lead_p = False
        self.marker = self.ref_id = None
        self.lead_text = ""
        self.lead_refs = []
        self.reference_urls = {}
        self.footnotes = {}
        self.section_order = []
        self.article_order = []
        self.panel_items = []
        self.in_facts_list = False
        self.in_family_section = False
        self.in_fact_label = False
        self.fact_labels = []
        self.family_links = []
        self.external_outside_refs = []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.active_link = attrs.get("href")
            if attrs.get("class") == "photo-link":
                self.photo_links.append(attrs)
        if tag == "img" and self.active_link:
            self.linked_images.append((attrs.get("src"), self.active_link))
        key = attrs.get("id", "")
        if tag == "article":
            self.in_article = True
        if self.in_article:
            if key == "overview":
                self.in_lead = True
                self.article_order.append(key)
            if tag == "p" and self.in_lead:
                self.in_lead_p = True
            if tag == "aside":
                self.in_panel = True
                self.article_order.append("panel")
            if attrs.get("class") == "entry":
                self.article_order.append("entry")
            if tag == "section" and not self.in_panel:
                self.section_order.append(key)
                self.in_refs = key == "references"
            if tag == "section" and key == "related" and self.in_panel:
                self.in_family_section = not self.in_facts_list
            if tag == "figure" and self.in_panel:
                self.panel_items.append("figure")
            if key == "voice" and self.in_panel:
                self.panel_items.append(key)
            if tag == "dl" and self.in_panel:
                self.in_facts_list = True
            if self.in_facts_list and tag == "dt":
                self.in_fact_label = True
            if tag == "sup" and key.startswith("cite-"):
                self.marker = key
            if tag == "li" and key.startswith("ref-"):
                self.ref_id = key
                self.reference_urls[key] = []
            if tag == "a":
                url = attrs["href"]
                if self.in_family_section and url.endswith(".html"):
                    self.family_links.append(url)
                if self.marker:
                    self.footnotes[self.marker] = url
                    if self.in_lead_p:
                        self.lead_refs.append(url)
                if url.startswith(("http://", "https://")):
                    if self.in_refs and self.ref_id:
                        self.reference_urls[self.ref_id].append(url)
                    else:
                        self.external_outside_refs.append(url)
        if tag == "h1":
            self.in_heading = True
        if self.in_heading and tag == "img":
            self.heading_images.append((self.heading_text, attrs.get("src"), attrs.get("alt")))
        if tag in {"p", "style"}:
            self.text_tag = tag
        if tag == "script":
            self.text_tag = "catalog" if attrs.get("id") == "catalog" else "script"
        if tag == "li" and "data-code" in attrs:
            self.rows.append(attrs["data-code"])
            self.row_code = attrs["data-code"]
            self.row_name = ""
        if self.row_code and tag == "img":
            self.index_icons.append((self.row_code, self.row_name, attrs.get("src"), attrs.get("alt")))
        if tag == "input" and attrs.get("type") == "search":
            self.search_inputs += 1
        if tag == "a" and "data-region" in attrs:
            self.region_links[attrs["data-region"]] = attrs["href"]
            if attrs.get("aria-current") == "page":
                self.current_region = attrs["data-region"]
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "a":
            self.links.append(attrs["href"])
        if tag == "link":
            self.assets.append(attrs["href"])
        if "src" in attrs:
            self.assets.append(attrs["src"])
            if tag in {"audio", "img"}:
                self.media.append((tag, attrs["src"]))

    def handle_data(self, data):
        if self.in_lead_p and not self.marker:
            self.lead_text += data
        if self.in_panel and data in ("Quick facts", "In the same family"):
            self.panel_items.append(data)
        if self.in_fact_label:
            self.fact_labels.append(data)
        if self.row_code:
            self.row_name += data
        if self.in_heading:
            self.heading_text += data
        if self.text_tag == "style":
            self.styles.append(data)
        elif self.text_tag == "catalog":
            self.catalog += data
        elif self.text_tag == "script":
            self.scripts.append(data)
        elif self.text_tag == "p":
            self.paragraphs.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            self.active_link = None
        if tag == "dt":
            self.in_fact_label = False
        if tag == "dl":
            self.in_facts_list = False
        if tag == "article":
            self.in_article = False
        if tag == "aside":
            self.in_panel = False
        if tag == "p" and self.in_lead:
            self.in_lead = self.in_lead_p = False
        if tag == "sup":
            self.marker = None
        if tag == "li":
            self.ref_id = None
        if tag == "section":
            self.in_refs = False
            self.in_family_section = False
        if tag == "li":
            self.row_code = None
        if tag == "h1":
            self.in_heading = False
        if self.text_tag == tag or tag == "script":
            self.text_tag = None


def check(file, condition, message):
    if not condition:
        raise ValueError(f"{file}: {message}")


def validate():
    birds = load_birds()
    audio = read(DATA / "audio.json")
    spectra = read(DATA / "spectrograms.json")
    check("spectrograms", spectra.keys() == audio.keys(), "Spectrogram coverage differs from recordings")
    credits = read(DIST / "credits.json")
    pages = {file: Page(file) for file in DIST.rglob("*.html")}
    expected_pages = {DIST / "species" / (code + ".html") for code in birds}
    index_pages = {DIST / name for name in INDEX_FILES.values()}
    check(DIST, pages.keys() == expected_pages | index_pages | {DIST / "about.html"}, "Unexpected page set")
    index = pages[DIST / "index.html"]
    check("index", all("species/" + code + ".html" in index.links for code in birds), "Missing index entry")
    check("credits", credits.keys() == birds.keys(), "Credits do not cover the full index")
    data = read(DIST / "articles.json")["species"]
    check("articles", data.keys() == birds.keys(), "Offline article data and regional index disagree")
    expected_images = {DIST / bird["photo"] for bird in data.values()}
    expected_images.update(DIST / bird["nativeRange"]["path"] for bird in data.values())
    check("images", set((DIST / "species/images").glob("*.jpg")) == expected_images,
          "Expected only one current photograph and one range map per species; remove legacy or stale images")
    check("audio", audio.keys() <= birds.keys(), "Recording with no article")
    catalog = json.loads(index.catalog)
    check("catalog", [rec["code"] for rec in catalog] == list(birds), "Search catalog differs from species list")
    for region, filename in INDEX_FILES.items():
        page = pages[DIST / filename]
        expected = [code for code, bird in birds.items() if region == "all" or region in bird["regions"]]
        check(filename, page.rows == expected, "Regional index membership or ordering differs")
        check(filename, page.index_icons == [(code, birds[code]["commonName"], f"species/emoji/{code}-32.png", "")
                                             for code in expected], "Index emoji must follow the matching name")
        check(filename, page.region_links == INDEX_FILES and page.current_region == region, "Region navigation differs")
        check(filename, all("species/"+code+".html" in page.links for code in expected), "Missing article link")
    for file, page in pages.items():
        check(file, "".join(page.styles) == ATLAS_CSS, "Offline page is missing its embedded stylesheet")
        check(file, page.search_inputs == 1, "Expected one search field")
        check(file, page.catalog == index.catalog and page.scripts == [ATLAS_JS], "Missing self-contained offline search")
        for url in page.assets:
            parts = urlsplit(url)
            check(file, not parts.scheme and not parts.netloc, f"Remote asset {url}")
            asset = (file.parent / unquote(parts.path)).resolve()
            check(file, asset.is_relative_to(file.parent), f"Local preview needs a file outside the page folder: {url}")
        for url in page.links + page.assets:
            parts = urlsplit(url)
            if parts.scheme in {"http", "https"}:
                continue
            check(file, not parts.scheme and not parts.netloc, f"Unexpected link {url}")
            dest = (file.parent / unquote(parts.path)).resolve() if parts.path else file
            check(file, dest.is_relative_to(DIST) and dest.is_file(), f"Unresolved local link {url}")
            if parts.fragment and dest in pages:
                check(file, unquote(parts.fragment) in pages[dest].ids, f"Missing section {url}")
    check("fun facts", len({r["fieldNotes"]["fact"]["text"] for r in data.values()}) == len(birds),
          "Fun facts must be species-specific")
    for code, bird in birds.items():
        page = pages[DIST / "species" / (code + ".html")]
        required = {"habitat", "behavior", "overview", "voice", "records", "references", "fun-fact", "native-range", "local-rarity"}
        check(code, required <= page.ids, "Missing article section")
        image = bird["articlePhoto"]
        photo = "species/images/" + image["filename"]
        check(code, image["width"] == 640 and image["height"] > 0,
              "Article photographs must be 640 pixels wide")
        check(code, page.media.count(("img", "images/" + image["filename"])) == 1, "Article photo differs from species")
        check(code, page.linked_images.count(("images/" + image["filename"], image["originalURL"])) == 1 and
              len(page.photo_links) == 1 and page.photo_links[0].get("target") == "_blank" and
              {"noopener", "noreferrer"} <= set(page.photo_links[0].get("rel", "").split()),
              "Article photo must open its full-resolution original in a protected new tab")
        check(code, hashlib.sha256((DIST / photo).read_bytes()).hexdigest() == image["sha256"], "Photo checksum mismatch")
        credit = credits[code]
        record = data[code]
        icon = f"emoji/{code}.png"
        check(code, page.heading_text == bird["commonName"] and
              page.heading_images == [(bird["commonName"], icon, "")], "Heading must end with its species emoji")
        check(code, record["emoji"] == f"species/{icon}", "Incorrect article emoji path")
        check(code, (DIST / record["emoji"]).read_bytes() == (EMOJI / f"{code}-256.png").read_bytes(),
              "Heading emoji differs from the pack")
        check(code, record["emojiSmall"] == f"species/emoji/{code}-32.png" and
              (DIST / record["emojiSmall"]).read_bytes() == (EMOJI / f"{code}-32.png").read_bytes(),
              "Small emoji differs from the pack")
        intro = record["introduction"]
        check(code, len(intro) == 2 and all(p["text"].endswith((".", "!", "?")) for p in intro),
              "Expected two complete opening sentences")
        check(code, intro[0]["text"].startswith("The " + bird["commonName"]), "Opening species name differs")
        check(code, record["overview"] == " ".join(p["text"] for p in intro), "Offline introduction differs")
        check(code, page.lead_text.strip() == record["overview"],
              "Introduction text or inline citations differ")
        cited_intro = intro[-1:] if intro[0]["source"] == intro[1]["source"] else intro
        check(code, len(page.lead_refs) == len(cited_intro), "Unexpected opening citation count")
        for part, anchor in zip(cited_intro, page.lead_refs):
            check(code, page.reference_urls[anchor[1:]][0] == part["source"], "Wrong source for opening sentence")
        check(code, page.section_order[-1] == "references" and "records" in page.section_order,
              "References must follow the local seasonal notes")
        check(code, page.section_order[:2] == ["identification", "fun-fact"] and
              page.section_order.index("native-range") < page.section_order.index("records"),
              "Field note or map order differs")
        relatives = {k for k, other in birds.items() if k != code and other["family"] == bird["family"]}
        linked = [href.removesuffix(".html") for href in page.family_links]
        check(code, page.fact_labels[-2:] == ["Chicago", "Boston"] and "Local rarity" not in page.fact_labels,
              "Expected one Quick facts row for each city")
        check(code, "related" in page.ids and "In the same family" not in page.fact_labels and
              len(set(linked)) == min(3, len(relatives)) and set(linked) <= relatives,
              "Family links must appear in their own section")
        for item in record["fieldNotes"].values():
            check(code, item["source"] in page.links and item["text"].splitlines()[0] in page.paragraphs,
                  "Missing sourced extended note")
        mapping = record["nativeRange"]
        roles = {s["role"] for s in mapping["sources"]}
        check(code, (mapping["width"], mapping["height"]) == (900, 560) and
              mapping["extent"] == "lower48" and mapping["legend"] and
              {"account", "cartography", "boundaries"} <= roles, "Missing map extent, key or provenance")
        path = mapping["path"]
        check(code, page.media.count(("img", path.removeprefix("species/"))) == 1 and
              (DIST / path).read_bytes().startswith(b"\xff\xd8") and all(s["url"] in page.links for s in mapping["sources"]),
              "Missing credited range image")
        check(code, page.article_order == ["overview", "panel", "entry"], "Incorrect article reading order")
        check(code, "identification" in page.ids and
              page.panel_items == ["figure", "voice", "Quick facts", "In the same family"], "Incorrect article panel order")
        check(code, page.external_outside_refs == [image["originalURL"]],
              "Only the full-resolution photo link may appear outside the references")
        check(code, all(f"ref-{i}" in page.ids for i in range(1, len(page.reference_urls) + 1)),
              "Skipped reference number")
        for marker, target in page.footnotes.items():
            check(code, target[1:] in page.reference_urls and "#" + marker in page.links,
                  "Citation or its return link is missing")
        check(code, record["article"] == "species/" + code + ".html" and record["photo"] == photo, "Article data paths differ")
        check(code, credit["photo"]["path"] == photo, "Photo credit path differs")
        check(code, all(credit["photo"][key] == image[key] for key in
                        ("width", "height", "sha256", "imageURL", "originalURL", "licenseURL")),
              "Photo provenance differs from its source record")
        check(code, all(record[key].strip() for key in ("overview", "habitat", "behavior")), "Missing article prose")
        check(code, credit["photo"]["source"] in page.links and credit["photo"]["licenseURL"] in page.links, "Missing photo credit")
        check(code, credit["photo"]["originalURL"] in page.links, "Missing original photograph link")
        check(code, credit["photo"].get("attribution") == image.get("attribution"), "Missing requested photo attribution")
        check(code, all(source["url"] in page.links for source in credit["textSources"]), "Missing article source")
        recordings = [src for kind, src in page.media if kind == "audio"]
        expected = [audio[code]["path"]] if code in audio else []
        expected_credit = dict(audio[code], path="species/" + audio[code]["path"]) if code in audio else None
        check(code, recordings == expected and credit["audio"] == expected_credit, "Recording and credit disagree")
        check(code, record["recording"] == (expected_credit["path"] if expected_credit else None), "Recording path differs")
        if code in audio:
            record = audio[code]
            check(code, record["sourceURL"] in page.links and record["licenseURL"] in page.links, "Missing audio credit")
            check(code, hashlib.sha256((DIST / expected_credit["path"]).read_bytes()).hexdigest() == record["sha256"], "Recording checksum mismatch")
            spectrum = spectra[code]
            path = "species/" + spectrum["path"]
            image = (DIST / path).read_bytes()
            check(code, image[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', image[16:24]) == (320, 112), "Invalid spectrogram dimensions")
            check(code, spectrum["sourceSha256"] == record["sha256"] and hashlib.sha256(image).hexdigest() == spectrum["sha256"], "Spectrogram source or image changed")
            check(code, page.media.count(("img", spectrum["path"])) == 1 and data[code]["spectrogram"] == path, "Missing recording spectrogram")
            check(code, credit["spectrogram"]["derivedFrom"] == expected_credit["path"], "Missing spectrogram source attribution")
    files = set(pages) | {DIST / name for name in ["credits.json", "articles.json", "README.txt", "preview-portraits.js"]}
    files.update((file.parent / url).resolve() for file, page in pages.items() for url in page.assets)
    print(f"Verified {len(birds)} two-sentence articles, source citations and backlinks, distinct fun facts, native range images, heading emoji and photos, {len(audio)} recordings and all local page links.")
    return sorted(files)


def package(files):
    out = WORK / "output" / "bird-atlas.zip"
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as directory:
        temp = Path(directory) / out.name
        with ZipFile(temp, "w") as archive:
            for file in files:
                name = "bird-atlas/" + file.relative_to(DIST).as_posix()
                storage = ZIP_STORED if file.suffix in {".mp3", ".jpg"} else ZIP_DEFLATED
                archive.write(file, name, compress_type=storage)
        with ZipFile(temp) as archive:
            check(temp, len(archive.infolist()) == len(files), "Incomplete archive")
            check(temp, archive.testzip() is None, "Archive checksum failure")
        temp.replace(out)
    print(f"{out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="store_true", help="write and verify output/bird-atlas.zip")
    args = parser.parse_args()
    files = validate()
    if args.archive:
        package(files)
