"""Build the assets and navigation shared by the station and offline sample."""
import json
from pathlib import Path
import re
from rarity_data import seasonal_catalog

SOURCE = Path(__file__).resolve().parent
MAST = (SOURCE.parent / "field-guide/assets/mast.css").read_text()


def station_mode_support(page, *, embedded=False, hub=False):
    """Attach the same saved station mode to dashboards, controls and guide pages."""
    if 'data-station-mode-support' in page:
        return page
    options = json.dumps({"hub": hub, "embedded": embedded}, separators=(",", ":"))
    script = (SOURCE / "station-mode.js").read_text().replace("/*STATION_MODE_OPTIONS*/", options)
    # Only live station plots require an encoder. Wiki plots are static guide media.
    css = 'html[data-station-embedded] #spectrum{display:none!important}'
    page = page.replace("</head>", '<style>' + css + '</style><script data-station-mode-support>' + script + '</script></head>')
    if 'id="station-mode-form"' in page:
        page = page.replace("</body>", '<script>' + (SOURCE / "station-mode-settings.js").read_text() + '</script></body>')
    return page


def activity_styles(*, embedded=False):
    css = MAST + (SOURCE / "activity.css").read_text()
    if not embedded:
        css += (SOURCE / "booper.css").read_text()
    return css


def dashboard_features(page, *, embedded=False):
    """Remove optional play UI at build time, including links on guide/control pages."""
    if embedded:
        page = re.sub(r'<!--booper:start-->.*?<!--booper:end-->\s*', '', page, flags=re.S)
        page = re.sub(r'<a\b[^>]*href="[^"]*#booper"[^>]*>[^<]*</a>', '', page)
    return page


def activity_script(species, *, embedded=False):
    catalog = json.dumps(seasonal_catalog(species or ()), ensure_ascii=False, separators=(",", ":"))
    activity = '"use strict";\nconst birdAtlasRarity = ' + catalog + ';\n' + (SOURCE / "activity.js").read_text().replace("../field-guide/dist/", "atlas/")
    if embedded:
        return activity
    mass_ranges = json.loads((SOURCE / "booper-mass-ranges.json").read_text())
    birds = []
    for code, bird in species.items():
        if not bird["emoji"] or not bird["recording"]:
            continue
        mass = (bird.get("traits") or {}).get("massGrams")
        if mass is None:
            low, high = mass_ranges[code]["rangeGrams"]
            mass = (low + high) / 2
        birds.append((code, bird["commonName"], mass))
    booper = '"use strict";\nconst booperBirds = ' + json.dumps(birds, separators=(",", ":")) + ";\n" + (SOURCE / "booper.js").read_text()
    return booper + "\n" + activity


def control_page(name, *, embedded=False):
    page = (SOURCE / (name + ".html")).read_text()
    page = page.replace('href="index.html', 'href="../index.html').replace("../field-guide/dist/index-chicago.html", "index-chicago.html")
    page = page.replace('<link rel="stylesheet" href="../field-guide/assets/mast.css">', "<style>" + MAST + "</style>")
    page = page.replace('<link rel="stylesheet" href="station.css">', "<style>" + (SOURCE / "station.css").read_text() + "</style>")
    page = page.replace('data-example="assets/', 'data-example="../assets/')
    if name == "settings":
        catalog = (SOURCE / "detector-birds.json").read_text().replace("<", "\\u003c")
        page = page.replace('id="catalog"></script>', 'id="catalog">' + catalog + '</script>')
    return dashboard_features(page, embedded=embedded)


def guide_navigation(page, relative, region, *, embedded=False):
    if page.count("<!--activity-navigation-->") != 1:
        raise ValueError("Rebuild the field guide archive before packaging the dashboard.")
    dashboard = "../" * len(relative.parts) + "index.html"
    link = f'<a class="activity-link" href="{dashboard}#{region}/day"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V13h3v7zm6 0V4h3v16zm6 0V9h3v11z" fill="currentColor" stroke="none"/></svg>Activity</a>'
    link += f'<a class="register-nav" href="{dashboard}#{region}/register">Register</a>'
    station_root = "../" * (len(relative.parts) - 1)
    settings_link = f'<a href="{station_root}status.html">Status</a><a href="{station_root}settings.html">Settings</a>'
    booper_link = "" if embedded else f'<a href="{dashboard}#booper">Who’s Calling?</a>'
    page = page.replace("<!--activity-navigation-->", link).replace("<!--activity-settings-->", settings_link + booper_link)
    page = page.replace(f'class="brand" href="{station_root}index.html"', f'class="brand" href="{dashboard}#{region}/day"')
    return page
