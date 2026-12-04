"""Build the browsable, offline Bird Atlas from the regional packs and credited records."""
import hashlib
import html
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from rarity import rarity_catalog
from preview_crops import portrait_script

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
DIST = HERE / "dist"
DATA = HERE / "data"
EMOJI = WORK / "bird-emoji" / "web"
ATLAS_CSS = "\n".join((HERE / "assets" / name).read_text(encoding="utf-8") for name in ("mast.css", "atlas.css"))
ATLAS_JS = (HERE / "assets/atlas.js").read_text(encoding="utf-8")
REGIONS = {"chicago": "Greater Chicago", "boston": "Greater Boston"}
INDEX_FILES = {"all": "index.html", **{key: f"index-{key}.html" for key in REGIONS}}
CHECKLISTS = {
    "chicago": ("Chicago Bird Alliance", "https://chicagobirdalliance.org/blog/2022/4/birds-of-the-greater-chicago-area-checklist7"),
    "boston": ("Mass Audubon county checklists", "https://www.massaudubon.org/content/download/52680/file/CompleteCounty_Checklist2022_alpha.pdf"),
    "harbor": ("Boston Harbor Islands bird checklist", "https://www.nps.gov/boha/getinvolved/supportyourpark/upload/BOHA_birds_11X17-zFold-2.pdf"),
}

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def esc(value):
    return html.escape(str(value), quote=True)

def link(url, title):
    return f'<a href="{esc(url)}">{esc(title)}</a>'

def source_link(which):
    title, url = CHECKLISTS[which]
    return link(url, title)

def paragraphs(text):
    if not text:
        return ""
    return "".join(f"<p>{esc(p.strip())}</p>" for p in re.split(r"\n+", text) if p.strip())

def search_form(action):
    icon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/></svg>'
    return f'<form class="search-box" action="{action}" role="search" hidden><input aria-label="Search species" type="search" name="q" placeholder="Search birds" autocomplete="off"><button aria-label="Search" type="submit">{icon}</button><div class="picklist" hidden></div></form>'

def sheet(title, content, root, catalog, subtitle="", directory=False):
    header_search = "" if directory else search_form(root + "index.html")
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Bird Atlas</title><meta name="description" content="{esc(subtitle or title)}">
<style>{ATLAS_CSS}</style></head>
<body data-root="{root}"><a class="skip" href="#main">Skip to content</a>
<header class="mast"><div class="mast-inner"><a class="brand" href="{root}index.html"><span class="brand-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 10v4m4-8v12m5-16v20m5-15v10m4-8v6"/></svg></span>Bird Atlas</a>
<nav aria-label="Main navigation"><!--activity-navigation--><a class="current" href="{root}index.html" aria-current="{'page' if directory else 'location'}"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.5C8.5 4 5 4 2.5 5v14c3-1.2 6.5-.9 9.5 1.4 3-2.3 6.5-2.6 9.5-1.4V5c-2.5-1-6-.9-9.5 1.5zm0 0v13"/></svg>Index</a><!--activity-settings--></nav>
{header_search}</div></header>
<main id="main" class="page">{content}</main>
<footer><div class="wrap"><span>Bird Atlas · Regional field guide</span><span><a href="{root}index.html">Index</a> &nbsp;·&nbsp; <a href="{root}about.html">Sources and credits</a></span></div></footer>
<script type="application/json" id="catalog">{catalog}</script><script>{ATLAS_JS}</script></body></html>'''

def load_birds():
    taxonomy = read(WORK / "birdnet-go/internal/classifier/data/genus_taxonomy.json")
    birds = {}
    for region in REGIONS:
        folder = WORK / "regional-packs" / ("greater-" + region)
        for row in read(folder / "species.json")["species"]:
            code = row["code"]
            if code not in birds:
                bird = dict(row, aliases=set(), checklistAliases=set(), regions=[], regionalEvidence={}, image=folder / row["photo"])
                names = [row["scientificName"], *row["lookupNames"]]
                genus = next((taxonomy["species_index"][n.lower()] for n in names
                              if n.lower() in taxonomy["species_index"]), row["scientificName"].split()[0])
                taxon = taxonomy["genera"].get(genus.lower(), {})
                bird["family"] = taxon.get("family", "")
                bird["familyCommon"] = taxon.get("family_common", "")
                bird["order"] = taxon.get("order", "")
                birds[code] = bird
            bird = birds[code]
            if bird["sha256"] != row["sha256"] or bird["scientificName"] != row["scientificName"]:
                raise ValueError(f"Conflicting regional records for {code}")
            bird["aliases"].update(row["lookupNames"] + row["checklistNames"])
            bird["checklistAliases"].update(n for n in row["checklistNames"] if n.casefold() != bird["commonName"].casefold())
            bird["regions"].append(region)
            bird["regionalEvidence"][region] = row["checklistSources"]
    originals = read(DATA / "article-photos.json")
    if originals.keys() != birds.keys():
        raise ValueError("Article photographs must cover every species exactly once")
    for code, bird in birds.items():
        source = originals[code]
        bird["articlePhoto"] = dict(source, image=HERE / "media/photos" / f"{code}.jpg",
                                    filename=f'{code}-{source["sha256"][:16]}.jpg')
    return dict(sorted(birds.items(), key=lambda x: x[1]["commonName"].casefold()))

class Citations:
    """Number each source on first use and link its entry back to each occurrence."""
    def __init__(self, sources):
        self.sources = {s["url"]: s for s in sources}
        self.numbers = {}
        self.uses = defaultdict(int)

    def cite(self, url):
        number = self.numbers.setdefault(url, len(self.numbers) + 1)
        self.uses[url] += 1
        mark = f"cite-{number}-{self.uses[url]}"
        return (f'<sup class="citation" id="{mark}"><a href="#ref-{number}" '
                f'aria-label="Reference {number}">[{number}]</a></sup>')

    def add(self, url, title, **metadata):
        self.sources.setdefault(url, dict(url=url, title=title, **metadata))
        return self.cite(url)

    def render(self):
        items = []
        for url, n in self.numbers.items():
            source = self.sources[url]
            parts = [link(url, source["title"])]
            if source.get("credit"):
                parts.append(esc(source["credit"]))
            if source.get("originalURL"):
                parts.append(link(source["originalURL"], source.get("originalLabel", "Original species account")))
            if source.get("licenseUrl"):
                parts.append(link(source["licenseUrl"], source["license"]))
            elif source.get("license"):
                parts.append(esc(source["license"]))
            backs = " ".join(f'<a href="#cite-{n}-{i}" aria-label="Back to citation {n}, occurrence {i}">↩{i if self.uses[url] > 1 else ""}</a>'
                             for i in range(1, self.uses[url] + 1))
            items.append(f'<li id="ref-{n}">{" · ".join(parts)} <span class="backlinks">{backs}</span></li>')
        return '<ol class="references">' + "".join(items) + '</ol>'


def cited_paragraphs(text, marks):
    content = paragraphs(text)
    return content[:-4] + marks + "</p>" if content else ""


def season_summary(row, area, name):
    seasons = area["seasons"]
    groups = []
    for i, rating in enumerate(row["values"]):
        if groups and groups[-1][0] == rating:
            groups[-1][2] = i
        else:
            groups.append([rating, i, i])
    phrases = []
    for rating, first, last in groups:
        if rating in (None, "-"):
            continue
        frequency = area["legend"][rating].lower()
        start, end = seasons[first]["label"].lower(), seasons[last]["label"].lower()
        if first == 0 and last == len(seasons) - 1:
            period = "year-round"
        elif first == last:
            period = "in " + start
        else:
            period = f"from {start} through {end}"
        phrases.append(f"{frequency} {period}")
    notes = {
        "Regular nesting documented in the checklist area.": "The species nests regularly in the area.",
        "Occasional nesting documented in the checklist area.": "The species occasionally nests in the area.",
        "Rare visitor in the checklist appendix. No seasonal ratings were assigned.": "The appendix lists the species as a rare visitor without assigning a seasonal rating.",
        "Recorded in the NPS coastal breeding survey or in earlier park nesting records.": "The park has breeding records from its coastal survey or earlier nesting reports.",
        "Concentrated in particular parts of the checklist area.": "Sightings are concentrated in particular parts of the area.",
        "Flagged as a vagrant or accidental visitor by NPS.": "The National Park Service lists the species as a vagrant or accidental visitor.",
        "Historically expected in the park. NPS had no recent detections when the checklist was compiled.": "The species was historically expected in the park. The park reported no recent detections when it compiled the checklist.",
    }
    sentences = []
    if phrases:
        timing = phrases[0] if len(phrases) == 1 else ", ".join(phrases[:-1]) + " and " + phrases[-1]
        sentences.append(f"The checklist describes the {name} as {timing}.")
    sentences.extend(notes.get(note, note) for note in row["notes"])
    return " ".join(sentences) or "The checklist records the species without assigning a seasonal frequency rating."


def geography(bird, seasons, refs, article):
    records = []
    locations = []
    note = article.get("regionalNote")
    if note:
        locations.append(cited_paragraphs(note["text"], refs.add(note["url"], note["source"])))
    rows = seasons["species"].get(bird["code"], [])
    for row in rows:
        area = seasons["regions"][row["region"]]
        label = area["label"]
        if sum(r["region"] == row["region"] for r in rows) > 1:
            label += " · " + row["sourceName"]
        notes = article.get("seasonalProse", {}).get(row["region"]) or season_summary(row, area, bird["commonName"])
        cite = refs.add(area["sourceURL"], area["sourceTitle"], credit=area["scope"])
        records.append(f'<p><strong>{esc(label)}.</strong> {esc(notes)}{cite}</p>')
        if any(row["values"]):
            columns = "".join(f'<th scope="col">{esc(s["label"])}<small>{esc(s["period"])}</small></th>' for s in area["seasons"])
            values = "".join(f'<td>{esc(area["legend"].get(v, "—"))}</td>' for v in row["values"])
            blank = f'<p class="seas-note">{esc(area["blankMeaning"])}</p>' if None in row["values"] else ""
            records.append(f'<details class="season-detail"><summary>Seasonal checklist table</summary><div class="seas-wrap"><table class="seasons" aria-label="{esc(label)} seasonal occurrence"><thead><tr>{columns}</tr></thead><tbody><tr>{values}</tr></tbody></table></div>{blank}</details>')
    for region, evidence in bird["regionalEvidence"].items():
        if region == "chicago" and not any(r["region"] == "chicago" for r in rows):
            which = "rare-bird appendix" if any("rare appendix" in x for x in evidence) else "main checklist"
            cite = refs.add(CHECKLISTS["chicago"][1], seasons["regions"]["chicago"]["sourceTitle"])
            records.append(f'<p><strong>Greater Chicago.</strong> The {which} includes this species without seasonal ratings.{cite}</p>')
        if region == "boston":
            counties = [x.partition(":")[2].strip() for x in evidence if x.startswith("Mass Audubon:")]
            if counties:
                places = ", ".join(counties[:-1]) + " and " + counties[-1] if len(counties) > 1 else counties[0]
                suffix = "counties" if len(counties) > 1 else "County"
                cite = refs.add(CHECKLISTS["boston"][1], "Mass Audubon · Massachusetts county checklists (2022)")
                locations.append(f'<p>In Greater Boston, Mass Audubon lists this species in {esc(places)} {suffix}.{cite}</p>')
            if "NPS: Boston Harbor Islands" in evidence and not any(r["region"] == "harbor" for r in rows):
                cite = refs.add(CHECKLISTS["harbor"][1], seasons["regions"]["harbor"]["sourceTitle"])
                records.append(f'<p><strong>Boston Harbor Islands.</strong> The park checklist includes this species without seasonal ratings.{cite}</p>')
    sections = []
    if records:
        sections.append(("records", "Local seasonal notes", "".join(records)))
    if locations:
        sections.append(("locations" if records else "records", "Location notes", "".join(locations)))
    return sections


def audio_section(record, subject, cue, refs):
    if not record:
        description = ""
        if cue:
            description = cited_paragraphs(cue["text"], refs.add(cue["url"], cue.get("source", "Voice account")))
        return '<div class="panel-block player" id="voice"><h2>Voice</h2><p class="note">No verified offline recording.</p>' + description + '</div>'
    path = record["path"]
    if Path(path).parent != Path("audio") or not (DIST / "species" / path).is_file():
        raise ValueError(f"Invalid audio path for {subject}")
    kind = record.get("type") or "Field recording"
    when_where = " · ".join(" ".join(x.split()) for x in (record.get("location"), record.get("date")) if x)
    note = f'<p class="note">{esc(record["note"])}</p>' if record.get("note") else ""
    cite = refs.add(record["sourceURL"], f'{record.get("source", "Field recording")} · {subject}',
                    credit="Recording by " + record["recorder"] + ".", license=record["license"], licenseUrl=record["licenseURL"])
    spectrum = record["spectrogram"]
    return f'''<div class="panel-block player" id="voice"><div class="recording-summary"><div><h2>Field recording</h2><p class="clip-title">{esc(kind[:1].upper()+kind[1:])}</p></div>
<img class="recording-spectrum" src="{esc(spectrum)}" width="320" height="112" loading="lazy" alt="{esc(subject)} recording spectrogram, time left to right and frequency from 0 to 8 kHz bottom to top" title="Full field recording · 0–8 kHz"></div>
<audio controls preload="metadata" aria-label="{esc(subject)} field recording" src="{esc(path)}">{link(path, "Open recording")}</audio>
<p>{esc(record["recorder"])}{cite}</p><p class="note">{esc(when_where)}</p>{note}</div>'''


def rarity_facts(code, catalog, refs):
    rows = []
    # The seasonal notes and cited checklists give the full definitions.
    short = {"Occasional or accidental": "Sporadic",
             "Unexpected visitor (Chicago appendix)": "Unexpected visitor",
             "Vagrant or accidental (park designation)": "Vagrant"}
    for station, area in catalog["regions"].items():
        values = catalog["species"][code][station]
        levels = area["levels"]
        known = sorted({v for v in values if v}, key=lambda v: (levels[v]["rank"], v))
        seasonal = [v for v in known if levels[v]["basis"] == "seasonal"]
        labels = {v: short.get(levels[v]["label"], levels[v]["label"]) for v in known}
        general = [labels[v] for v in known if levels[v]["basis"] == "checklist-wide"]
        if len(seasonal) > 1:
            status = labels[seasonal[0]] + "–" + labels[seasonal[-1]].lower()
        elif seasonal:
            status = labels[seasonal[0]]
            if not general and status != "Sporadic":
                status += " year-round" if all(v == seasonal[0] for v in values) else " (seasonal)"
        else:
            status = ""
        status = " · ".join(filter(None, [status, *general])) or "Unrated"
        cite = refs.add(area["sourceURL"], area["sourceTitle"], credit=area["scope"])
        # Preserve the original fragment for links into the rarity rows.
        anchor = "local-rarity" if station == "chicago" else "boston-rarity"
        rows.append(f'<div id="{anchor}"><dt>{esc(station.title())}</dt><dd>{esc(status)}{cite}</dd></div>')
    return "".join(rows)


def infobox(b, audio, traits, article, cue, refs, rarity, neighbors):
    photo = b["articlePhoto"]
    cite = refs.add(photo["photoURL"], "Photograph · " + b["commonName"],
                    credit=f'{photo.get("attribution", "Photograph by " + photo["authorName"])}. Via {photo["provider"]}.'
                           + (" Resized for this atlas." if photo.get("processing") else ""),
                    license=photo["licenseName"], licenseUrl=photo["licenseURL"],
                    originalURL=photo["originalURL"], originalLabel="Original photograph")
    figure = (f'<figure><a class="photo-link" href="{esc(photo["originalURL"])}" target="_blank" rel="noopener noreferrer" '
              f'aria-label="Open full-resolution photo of {esc(b["commonName"])} (opens in a new tab)" '
              f'title="Open full-resolution image" style="display:block;cursor:zoom-in">'
              f'<img width="{photo["width"]}" height="{photo["height"]}" src="images/{photo["filename"]}" alt="{esc(b["commonName"])}"></a>'
              f'<figcaption class="photo-note">Photo by {esc(photo["authorName"])}{cite}</figcaption></figure>')
    player = audio_section(audio, b["commonName"], cue, refs)
    family = f'{b["familyCommon"]} ({b["family"]})' if b["familyCommon"] else b["family"]
    rows = [("Family", esc(family)), ("Order", esc(b["order"]))]
    if b["checklistAliases"]:
        rows.append(("Checklist names", esc(", ".join(sorted(b["checklistAliases"])))))
    if traits:
        source = dict(title="AVONET · Tobias and colleagues (2022), dataset v7", license=traits["license"], licenseUrl=traits["licenseURL"])
        if traits.get("massGrams") is not None:
            mass = traits["massGrams"]
            value = f"{mass:,.3g} g" if mass < 100 else f"{mass:,.0f} g"
            rows.append(("Mean mass", value + refs.add(traits["sourceURL"], **source)))
        if article.get("dietNote"):
            diet = article["dietNote"]
            rows.append(("Diet", esc(diet["text"]) + refs.cite(diet["source"])))
        elif traits.get("diet"):
            rows.append(("Diet", esc(traits["diet"]) + refs.add(traits["sourceURL"], **source)))
    facts = "".join(f"<div><dt>{esc(k)}</dt><dd>{v}</dd></div>" for k, v in rows if v)
    facts += rarity_facts(b["code"], rarity, refs)
    if neighbors:
        relatives = "".join(f"<li>{species_link(other)}</li>" for other in neighbors)
        family_members = f'<ul>{relatives}</ul>'
    else:
        family_members = '<p>Sole representative in this guide.</p>'
    return (f'<aside class="panel" aria-label="Photo, sound and quick facts">{figure}{player}<div class="fact-sections">'
            f'<section class="panel-block" id="quick-facts"><h2>Quick facts</h2><dl>{facts}</dl></section>'
            f'<section class="panel-block" id="related"><h2>In the same family</h2>{family_members}</section></div></aside>')


def species_name(b, prefix="", heading=False):
    name = b["commonName"]
    size, suffix = (256, "") if heading else (32, "-32")
    loading = "" if heading else ' loading="lazy"'
    icon = f'<img class="species-emoji" src="{prefix}emoji/{b["code"]}{suffix}.png" width="{size}" height="{size}" alt=""{loading}>'
    # Keep the icon with the last word even when a long name wraps.
    last_break = max(name.rfind(" "), name.rfind("-")) + 1
    return f'{esc(name[:last_break])}<span class="name-end">{esc(name[last_break:])}{icon}</span>'

def species_link(b, prefix=""):
    return f'<a href="{prefix}{b["code"]}.html">{species_name(b, prefix)}</a>'

def range_figure(mapping, refs):
    citations = defaultdict(list)
    for source in mapping["sources"]:
        citations[source["role"]].append(refs.add(**source))
    def marks(role):
        return "".join(citations[role])
    keys = []
    for item in mapping.get("legend", []):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", item["color"]):
            raise ValueError(f"Invalid range map color for {name}")
        symbol = ' class="dot"' if item["label"] == "Recorded occurrence" else ""
        keys.append(f'<li><span{symbol} aria-hidden="true" style="background:{item["color"]}"></span>{esc(item["label"])}</li>')
    legend = '<ul class="map-key" aria-label="Map legend">' + "".join(keys) + '</ul>' if keys else ""
    provenance = esc(mapping["mapNote"]) + marks("cartography")
    if citations["original"]:
        provenance += " Original map" + marks("original") + "."
    provenance += " Map boundaries" + marks("boundaries") + "."
    note = f'<p>{esc(mapping["taxonNote"])}{marks("taxonomy")}</p>' if mapping.get("taxonNote") else ""
    return (f'<figure class="range-map"><img width="{mapping["width"]}" height="{mapping["height"]}" '
            f'loading="lazy" decoding="async" src="{esc(mapping["path"].removeprefix("species/"))}" alt="{esc(mapping["alt"])}">'
            f'<figcaption>{legend}{provenance}</figcaption></figure>{note}'
            f'<p class="range-account"><strong>Worldwide range.</strong> {esc(mapping["description"])}{marks("account")}</p>')


def article_page(b, article, audio, traits, cue, seasons, neighbors, catalog, rarity):
    name, latin = b["commonName"], b["scientificName"]
    refs = Citations(article["sources"])
    nav = link("../index.html", "Index")
    family = b["familyCommon"] or b["family"]
    if family:
        nav += ' <span class="sep">/</span> ' + link("../index.html?q=" + quote(b["family"]), family)
    title = f'<nav class="crumb" aria-label="Breadcrumb">{nav}</nav><div class="article-title"><h1>{species_name(b, heading=True)}</h1><p class="binomial" lang="la">{esc(latin)}</p></div>'
    intro = article["introduction"]
    sentences = []
    for i, part in enumerate(intro):
        mark = refs.cite(part["source"]) if i + 1 == len(intro) or intro[i + 1]["source"] != part["source"] else ""
        sentences.append(esc(part["text"]) + mark)
    lead = '<div class="lead" id="overview"><p>' + " ".join(sentences) + '</p></div>'
    panel = infobox(b, audio, traits, article, cue, refs, rarity, neighbors)

    def field_part(key):
        marks = "".join(refs.cite(url) for url in article["fieldSources"][key])
        addition = article["fieldNotes"][key]
        return cited_paragraphs(article[key], marks) + cited_paragraphs(addition["text"], refs.cite(addition["source"]))

    content = [("identification", "Identification", field_part("identification"))]
    fact = article["fieldNotes"]["fact"]
    content.append(("fun-fact", "Fun fact", cited_paragraphs(fact["text"], refs.cite(fact["source"]))))
    if cue and audio:
        description = cited_paragraphs(cue["text"], refs.add(cue["url"], cue.get("source", "Cornell Lab of Ornithology · Voice account")))
        if cue.get("quotation"):
            item = cue["quotation"]
            cite = refs.add(item["url"], item["title"], credit=item["credit"])
            description += f'<figure class="voice-quote"><blockquote>{esc(item["text"])}</blockquote><figcaption>{esc(item["author"])}{cite}</figcaption></figure>'
        content.append(("listening", cue.get("heading", "What to listen for"), description))
    content.extend([
        ("habitat", article.get("habitatHeading", "Habitat"), field_part("habitat")),
        ("behavior", article.get("behaviorHeading", "Behavior and natural history"), field_part("behavior")),
    ])
    mapping = article["nativeRange"]
    content.append(("native-range", mapping.get("title", "Native range"), range_figure(mapping, refs)))
    content.extend(geography(b, seasons, refs, article))
    content.append(("references", "References", refs.render()))
    topics = [("overview", "Overview"), ("voice", "Field recording" if audio else "Voice"),
              ("quick-facts", "Quick facts"), ("related", "In the same family")] + [(key, label) for key, label, _ in content]
    toc_items = "".join("<li>" + link("#" + key, label) + "</li>" for key, label in topics)
    toc = f'<nav class="toc" aria-label="On this page"><p>On this page</p><ul>{toc_items}</ul></nav>'
    body = "".join(f'<section id="{key}"><h2>{esc(label)}</h2>{text}</section>' for key, label, text in content)
    return sheet(name, title + f'<article class="article-grid">{toc}<div class="article-copy">{lead}{panel}'
                 f'<div class="entry">{body}</div></div></article>', "../", catalog, article["overview"][:180])


def index(birds, catalog, region):
    scoped = [b for b in birds.values() if region == "all" or region in b["regions"]]
    groups = defaultdict(list)
    for b in scoped:
        groups[b["commonName"][0].upper()].append(b)
    letters="".join(link("#letter-"+c,c) for c in sorted(groups))
    entries=[]
    for c, group in sorted(groups.items()):
        items = "".join(f'<li data-code="{b["code"]}">{species_link(b, "species/")}<i>{esc(b["scientificName"])}</i></li>' for b in group)
        entries.append(f'<section class="letter-group" id="letter-{c}"><h2>{c}</h2><ul class="birds">{items}</ul></section>')
    counts={k:sum(k in b["regions"] for b in birds.values()) for k in REGIONS}
    labels = {"all": "All regions", **{k: f"{v} ({counts[k]})" for k,v in REGIONS.items()}}
    tabs = []
    for key, filename in INDEX_FILES.items():
        selected = ' aria-current="page"' if key == region else ''
        tabs.append(f'<a href="{filename}" data-region="{key}"{selected}>{labels[key]}</a>')
    heading = "Species index" if region == "all" else REGIONS[region] + " species index"
    area = "Greater Chicago and Greater Boston" if region == "all" else REGIONS[region]
    cards = ''
    if region == "all":
        # Only the Index needs photo candidates. Keep article search catalogues
        # small and let each browser visit choose its own three offline cards.
        candidates = [dict(code=b["code"], photo="species/images/" + b["articlePhoto"]["filename"],
                           credit="Photo: " + b["articlePhoto"]["authorName"] + " · " +
                                  b["articlePhoto"]["licenseCode"] + ". Full credits in the species article.")
                      for b in scoped]
        data = esc(json.dumps(candidates, ensure_ascii=True, separators=(",", ":")))
        cards = '<div class="featured" data-birds="' + data + '" hidden></div>'
    page=f'''<div class="index-title"><h1>{heading}</h1><p>An illustrated field guide to {len(scoped)} birds documented in {area}.</p></div>
<div class="tools">{search_form(INDEX_FILES[region])}<nav class="regions" aria-label="Region">{"".join(tabs)}</nav></div>
<noscript><p>Use your browser’s Find command to search the names on this page.</p></noscript>
{cards}<p class="count" role="status">{len(scoped)} species</p><nav class="letters" aria-label="Species by first letter">{letters}</nav>
<div id="directory" data-region="{region}">{"".join(entries)}</div>'''
    return sheet(heading,page,"",catalog,directory=True)

def about(count, sounds, catalog):
    text=f'''<nav class="crumb">{link("index.html","Index")}</nav><div class="article-title"><h1>Sources and credits</h1></div>
<div class="about entry">
<section><h2>About this atlas</h2><p>The atlas brings together {count} species from the Greater Chicago and Greater Boston reference packs. A species shared by the two regions has one article. Names from the regional checklists and BirdNET v2.4 are searchable alongside the current scientific name. The {link("articles.json","offline article dataset (JSON)")} uses the same species codes as the regional packs. Every entry includes paths to its article and local media.</p></section>
<section><h2>Regional coverage</h2><p>Chicago follows the {source_link("chicago")}, covering Cook, DuPage, Grundy, Kane, Kendall, Lake, McHenry and Will counties in Illinois and Lake County in Indiana. The Boston pack uses {source_link("boston")} for Essex, Middlesex, Norfolk, Plymouth and Suffolk counties plus the {source_link("harbor")}.</p><p>The dates and places matter when interpreting a seasonal rating. Chicago’s source was revised in 2021. The Harbor Islands checklist draws on observations through October 2017 and describes the islands within the park. Mass Audubon’s county lists come from its 2022 Bird-a-thon. Quick facts summarize each checklist’s ratings across the seasons it scores. “Spotted!” uses the rating for the date and station shown. A bird in Chicago’s unexpected-visitor appendix or on the park’s vagrant list can qualify when it has no seasonal score. Ties go to the most recent detection. If every bird in the interval is unrated, the card shows the most recent sighting and labels it unrated.</p></section>
<section><h2>Natural history and measurements</h2><p>Each article opens with two sentences drawn from credited sources. Species names use the atlas spelling and capitalization. Select a citation number to see its source at the end of the article. Opening accounts draw on credited Wikipedia revisions, Wikipedia descriptions distributed in BirdNET+ Taxonomy, and National Park Service guides. Identification, habitat, behavior and fun facts include credited excerpts and adaptations from species accounts, individual USGS banding records, and findings from the research cited in each section. Descriptions adapted from {link("https://birdnet.cornell.edu/taxonomy/about","BirdNET+ Taxonomy")} and Wikipedia are shared under {link("https://creativecommons.org/licenses/by-sa/4.0/","CC BY-SA 4.0")}. These articles credit the contributors and link to the source species account. Family and order come from BirdNET-Go’s bundled Cornell/eBird taxonomy. When shown, mean mass and dietary categories come from {link("https://doi.org/10.6084/m9.figshare.16586228.v7","AVONET (Tobias and colleagues), dataset v7")}, under {link("https://creativecommons.org/licenses/by/4.0/","CC BY 4.0")}. A mean describes the species across measured individuals. It can differ from the mass of a bird in either region.</p></section>
<section><h2>Range maps</h2><p>Every map uses the same Albers equal-area view of the lower 48 states and nearby coastal waters. The legend identifies the colors used for each bird. Chicago and Boston are labeled for orientation.</p><p>Most seasonal ranges come from the {link("https://www.sciencebase.gov/catalog/item/5951527de4b062508e3b1e79","USGS Gap Analysis Project’s CONUS_2001 range maps")}. These maps describe seasonal use across watersheds. For species outside that coverage, the article identifies its original distribution map or the recorded observations used. Observation dots mark reported locations, and gaps can reflect uneven reporting. Each article credits its maps and gives the worldwide range account from {link("https://doi.org/10.2173/avilist.v2026","AviList v2026")}.</p></section>
<section><h2>Photographs and recordings</h2><p>Every species article includes a larger photograph from the source credited on its page, bundled for offline viewing. Photo references link to the source description, original image and individual reuse terms. Activity, shared clips and the guide reuse the same 640-pixel photograph; the browser crops it for each view. Full-resolution photographs open at their credited online sources. The atlas includes {sounds} credited field recordings from {link("https://doi.org/10.15468/qv0ksn","Xeno-canto")}. Each player gives the sound type from the recording record when available, together with the recordist, source and license. Check the location for each example. A recording may come from another part of the bird’s range.</p><p>Photo and audio licenses vary by work. Many recordings permit only noncommercial reuse. Each article links the individual media credits and licensing terms. {link("credits.json","Download the complete media credit list (JSON)")}</p></section>
</div>'''
    return sheet("Sources and credits",text,"",catalog)

def write():
    birds = load_birds()
    articles = read(DATA / "articles.json")
    audio = read(DATA / "audio.json")
    spectra = read(DATA / "spectrograms.json")
    if spectra.keys() != audio.keys():
        raise ValueError("Run field-guide/spectrograms.py to cover every recording")
    seasons = read(DATA / "seasons.json")
    regional_notes = read(DATA / "regional-notes.json")
    additions = read(DATA / "field-notes.json")
    ranges = read(DATA / "ranges.json")
    rarity = rarity_catalog(seasons, birds)
    if additions.keys() != birds.keys() or ranges.keys() != birds.keys():
        raise ValueError("Field notes and range maps must cover every atlas species")
    traits = read(DATA / "traits.json")
    listening = read(DATA / "listening.json")
    if articles.keys() != birds.keys():
        raise ValueError("Article codes differ from the regional index")
    article_dir = DIST / "species"
    missing = [code for code in birds if any(not (EMOJI / f"{code}-{size}.png").is_file() for size in (32, 256))]
    if missing:
        raise ValueError(f"Missing emoji for {len(missing)} species, including {', '.join(missing[:5])}")
    for folder in ("audio", "images", "emoji", "spectrograms"):
        (article_dir / folder).mkdir(parents=True, exist_ok=True)
    search_rows = [dict(name=b["commonName"], latin=b["scientificName"], code=code,
                        aliases=sorted(b["aliases"] - {b["commonName"], b["scientificName"]}),
                        family=" ".join([b["family"], b["familyCommon"]])) for code,b in birds.items()]
    catalog = json.dumps(search_rows, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    records={}
    credits={}
    by_family=defaultdict(list)
    for b in birds.values():
        if b["family"]: by_family[b["family"]].append(b)
    for code,b in birds.items():
        a=dict(articles[code], regionalNote=regional_notes.get(code))
        if code == "amerob":
            a.update(habitatHeading="Habitat and feeding", behaviorHeading="Nesting and behavior")
        a["fieldNotes"] = {k: additions[code][k] for k in ("identification", "habitat", "behavior", "fact")}
        mapping = ranges[code]
        pixels = (HERE / "media" / mapping["path"]).read_bytes()
        version = hashlib.sha256(pixels).hexdigest()[:16]
        range_path = f"species/images/{code}range-{version}.jpg"
        (DIST / range_path).write_bytes(pixels)
        a["nativeRange"] = dict(mapping, path=range_path)
        sources = {}
        for source in a["sources"]:
            sources[source["url"]] = source
        for source in additions[code]["sources"]:
            url = source["url"]
            if url in sources and url.startswith("https://en.wikipedia.org/w/index.php?oldid="):
                sources[url] = dict(sources[url], credit="Wikipedia contributors. This article includes excerpts and adaptations from the linked revision.")
            else:
                sources.setdefault(url, source)
        a["sources"] = list(sources.values())
        if len(a["introduction"]) != 2:
            raise ValueError(f"Expected two sourced sentences for {code}")
        a["overview"] = " ".join(part["text"] for part in a["introduction"])
        for key in ("identification","habitat","behavior","sources"):
            if not a.get(key): raise ValueError(f"Missing {key} for {code}")
        audio_record=audio.get(code)
        if audio_record:
            path = Path(audio_record["path"])
            if path != Path("audio") / (code + ".mp3"):
                raise ValueError(f"Invalid recording path for {code}")
            original = HERE / "media" / path
            if hashlib.sha256(original.read_bytes()).hexdigest() != audio_record["sha256"]:
                raise ValueError(f"Audio checksum mismatch for {code}")
            target = article_dir / path
            if not target.exists() or not target.samefile(original):
                shutil.copyfile(original, target)
            spectrum = spectra[code]
            image = HERE / "media" / spectrum["path"]
            if (spectrum["sourceSha256"] != audio_record["sha256"]
                    or Path(spectrum["path"]).parent != Path("spectrograms")
                    or hashlib.sha256(image.read_bytes()).hexdigest() != spectrum["sha256"]):
                raise ValueError(f"Stale or invalid spectrogram for {code}; run field-guide/spectrograms.py")
            shutil.copyfile(image, article_dir / spectrum["path"])
        photo = b["articlePhoto"]
        photo_path = "species/images/" + photo["filename"]
        if hashlib.sha256(photo["image"].read_bytes()).hexdigest() != photo["sha256"]:
            raise ValueError(f"Article photo checksum mismatch for {code}")
        shutil.copyfile(photo["image"], DIST / photo_path)
        emoji_path = f"species/emoji/{code}.png"
        emoji_small = f"species/emoji/{code}-32.png"
        shutil.copyfile(EMOJI / f"{code}-256.png", DIST / emoji_path)
        shutil.copyfile(EMOJI / f"{code}-32.png", DIST / emoji_small)
        family=by_family.get(b["family"],[])
        if len(family)>1:
            idx=family.index(b)
            neighbors=(family[idx+1:]+family[:idx])[:3]
        else:
            neighbors=[]
        article_audio = dict(audio_record, spectrogram=spectra[code]["path"]) if audio_record else None
        page=article_page(b,a,article_audio,traits.get(code),listening.get(code),seasons,neighbors,catalog,rarity)
        (DIST / "species" / (code+".html")).write_text(page,encoding="utf-8")
        sound = dict(audio_record, path="species/"+audio_record["path"]) if audio_record else None
        photo_credit = {"photographer": photo["authorName"], "provider": photo["provider"],
                        "licenseAsListed": photo["licenseCode"], "licenseURL": photo["licenseURL"],
                        "source": photo["photoURL"], "originalURL": photo["originalURL"],
                        "imageURL": photo["imageURL"], "width": photo["width"], "height": photo["height"],
                        "sha256": photo["sha256"], "path": photo_path}
        photo_credit.update({key: photo[key] for key in
                             ("sourceTitle", "sourceWidth", "sourceHeight", "retrievedAt", "attribution", "resolutionNote",
                              "inputSHA256", "inputWidth", "inputHeight", "processing")
                             if key in photo})
        credits[code]={"name":b["commonName"],"photo":photo_credit,"audio":sound,"nativeRange":a["nativeRange"],"textSources":a["sources"]}
        credits[code]["spectrogram"] = dict(spectra[code], path="species/" + spectra[code]["path"],
                                            derivedFrom=sound["path"]) if sound else None
        records[code] = {
            "commonName": b["commonName"], "scientificName": b["scientificName"],
            "family": b["family"], "familyCommon": b["familyCommon"], "order": b["order"],
            "aliases": sorted(b["aliases"]), "regions": b["regions"], "article": f"species/{code}.html",
            "overview": a["overview"], "introduction": a["introduction"], "identification": a["identification"],
            "habitat": a["habitat"], "behavior": a["behavior"], "fieldSources": a["fieldSources"],
            "fieldNotes": a["fieldNotes"], "nativeRange": a["nativeRange"], "rarity": rarity["species"][code],
            "listening": listening.get(code), "traits": traits.get(code),
            "photo": photo_path, "emoji": emoji_path, "emojiSmall": emoji_small,
            "recording": sound["path"] if sound else None,
            "spectrogram": "species/" + spectra[code]["path"] if sound else None,
            "sources": a["sources"], "checklistEvidence": b["regionalEvidence"],
            "regionalNote": regional_notes.get(code),
            **{key: a[key] for key in ("habitatHeading", "behaviorHeading", "dietNote", "seasonalProse") if key in a},
            "seasonalRecords": seasons["species"].get(code, [])
        }
    # This is generated output: keep only the current photo and map per bird.
    images = {Path(record["photo"]).name for record in records.values()}
    images.update(Path(record["nativeRange"]["path"]).name for record in records.values())
    for path in (article_dir / "images").glob("*.jpg"):
        if path.name not in images:
            path.unlink()
    (DIST/"credits.json").write_text(json.dumps(credits,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (DIST / "preview-portraits.js").write_text(portrait_script(), encoding="utf-8")
    dataset = {"seasonalLegends": seasons["regions"], "rarityRegions": rarity["regions"], "species": records}
    (DIST/"articles.json").write_text(json.dumps(dataset,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    for region, filename in INDEX_FILES.items():
        (DIST / filename).write_text(index(birds, catalog, region), encoding="utf-8")
    (DIST/"about.html").write_text(about(len(birds),len(audio),catalog),encoding="utf-8")
    (DIST/"README.txt").write_text(
        "Bird Atlas — Greater Chicago and Greater Boston\n\n"
        "Extract the entire folder, then open index.html in a browser. Keep the files together "
        "when copying the atlas to another computer or Raspberry Pi. The articles, search, photos, maps "
        "and recordings work offline.\n\n"
        f"This edition contains {len(birds)} species articles and {len(audio)} field recordings. "
        "Numbered citations lead to the references and individual media licenses at the end of each article. Open about.html for "
        "regional coverage, credits and an overview of the data sources.\n\n"
        "For use in other local software, articles.json and credits.json use the same species "
        "codes as the regional BirdNET-Go photo packs.\n", encoding="utf-8")
    print(f"Built {len(birds)} species articles with {len(audio)} recordings.")

if __name__ == "__main__":
    write()
