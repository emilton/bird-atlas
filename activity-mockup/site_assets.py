"""Build the assets and navigation shared by the station and offline sample."""
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
MAST = (SOURCE.parent / "field-guide/assets/mast.css").read_text()


def activity_script(species):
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
    return booper + "\n" + (SOURCE / "activity.js").read_text().replace("../field-guide/dist/", "atlas/")


def control_page(name):
    page = (SOURCE / (name + ".html")).read_text()
    page = page.replace('href="index.html', 'href="../index.html').replace("../field-guide/dist/index-chicago.html", "index-chicago.html")
    page = page.replace('<link rel="stylesheet" href="../field-guide/assets/mast.css">', "<style>" + MAST + "</style>")
    page = page.replace('<link rel="stylesheet" href="station.css">', "<style>" + (SOURCE / "station.css").read_text() + "</style>")
    page = page.replace('data-example="assets/', 'data-example="../assets/')
    if name == "settings":
        catalog = (SOURCE / "detector-birds.json").read_text().replace("<", "\\u003c")
        page = page.replace('id="catalog"></script>', 'id="catalog">' + catalog + '</script>')
    return page


def guide_navigation(page, relative, region):
    if page.count("<!--activity-navigation-->") != 1:
        raise ValueError("Rebuild the field guide archive before packaging the dashboard.")
    dashboard = "../" * len(relative.parts) + "index.html"
    link = f'<a class="activity-link" href="{dashboard}#{region}/day"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V13h3v7zm6 0V4h3v16zm6 0V9h3v11z" fill="currentColor" stroke="none"/></svg>Activity</a>'
    link += f'<a class="register-nav" href="{dashboard}#{region}/register">Register</a>'
    station_root = "../" * (len(relative.parts) - 1)
    settings_link = f'<a href="{station_root}status.html">Status</a><a href="{station_root}settings.html">Settings</a>'
    booper_link = f'<a href="{dashboard}#booper">Booper!</a>'
    page = page.replace("<!--activity-navigation-->", link).replace("<!--activity-settings-->", settings_link + booper_link)
    page = page.replace(f'class="brand" href="{station_root}index.html"', f'class="brand" href="{dashboard}#{region}/day"')
    return page
