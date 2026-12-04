"""Read real BirdNET-Go v2 sightings for the local, packaged Bird Atlas."""
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from hashlib import blake2s
import json
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlencode
from zoneinfo import ZoneInfo

from retention import GRACE, clip_path

BIRDS = """FROM detections d JOIN labels l ON l.id=d.label_id
JOIN label_types t ON t.id=l.label_type_id LEFT JOIN taxonomic_classes c ON c.id=l.taxonomic_class_id
WHERE t.name='species' AND (c.name='Aves' OR c.id IS NULL)"""
AUDIO = {".wav", ".mp3", ".ogg", ".m4a", ".flac", ".opus", ".aac"}


def paths():
    data = Path.home() / ".local/share/bird-atlas"
    db = Path(os.environ.get("BIRD_ATLAS_DATABASE", data / "observations.db")).expanduser()
    clips = Path(os.environ.get("BIRD_ATLAS_CLIPS", db.parent / "clips")).expanduser()
    return db, clips.resolve()


@lru_cache(maxsize=1)
def catalog():
    here = Path(__file__).resolve().parent
    path = here / "activity-species.json"
    from detector_settings import CATALOG
    birds = {name: [common, None] for name, common in json.loads(CATALOG.read_text())}
    birds.update(json.loads(path.read_text()))
    return birds


def metadata(names):
    known = catalog()
    return {n: known.get(n, [n, None]) for n in names}


def stamp(epoch, zone):
    at = datetime.fromtimestamp(epoch, zone)
    return [at.date().isoformat(), at.hour * 3600 + at.minute * 60 + at.second]


def midnight(day, zone):
    return int(datetime.combine(day, time.min, tzinfo=zone).timestamp())


def day_param(text):
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        raise ValueError("Use a date in YYYY-MM-DD format.")
    return date.fromisoformat(text)


def media(root, name):
    if not name or Path(name).suffix.lower() not in AUDIO:
        return None
    try:
        path = clip_path(root, name)
        return path if path.is_file() else None
    except (ValueError, OSError):
        return None


def read_activity(view, params, db, clips, zone, now=None, *, matches=None):
    now = now or datetime.now(zone)
    today = now.date()
    start = day_param(params["from"]) if "from" in params else None
    end = day_param(params["to"]) if "to" in params else None
    if start and end and start > end:
        raise ValueError("The start date must precede the end date.")
    result = {"source":"station", "state":"waiting", "date":today.isoformat(),
              "zone":now.astimezone(zone).tzname(), "species":{}}
    if view == "day":
        start = end = day_param(params["date"]) if "date" in params else today
        if start > today:
            raise ValueError("Choose today or an earlier date.")
        local_noon = datetime.combine(start, time(12), tzinfo=zone).astimezone(zone)
        result.update(rows=[], date=start.isoformat(), today=today.isoformat(), zone=local_noon.tzname())
    elif view == "register":
        result.update(entries=[], total=0, first=None, last=None)
    elif view == "calls":
        result["calls"] = []
        if not params.get("species"):
            raise ValueError("Choose a species.")
    else:
        raise ValueError("Unknown activity view.")
    if not db.is_file():
        return result
    birds, base_args = BIRDS, []
    if matches:
        # Probe the (station,detection) primary key for the selected rows rather
        # than loading every historical duplicate ID into a temporary set.
        birds += " AND NOT EXISTS (SELECT 1 FROM matched.atlas_match_members m WHERE m.station=? AND m.detection=d.id AND m.winner=0)"
        base_args.append(matches[1])
    qry, args = birds, list(base_args)
    if start:
        qry += " AND d.detected_at >= ?"
        args.append(midnight(start, zone))
    if end and end < date.max:
        qry += " AND d.detected_at < ?"
        args.append(midnight(end + timedelta(days=1), zone))
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=.6)) as con:
        if matches:
            con.execute("ATTACH DATABASE ? AS matched", (matches[0].resolve().as_uri() + "?mode=ro",))
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        if view == "day":
            sql = "SELECT d.id,l.scientific_name,d.detected_at,d.confidence,d.clip_name "+qry+" ORDER BY d.detected_at DESC,d.id DESC"
            names = set()
            clip_cutoff = now.timestamp() - GRACE
            for ident, name, epoch, score, clip in con.execute(sql,args):
                day, second = stamp(epoch, zone)
                names.add(name)
                recorded = epoch > clip_cutoff and bool(media(clips,clip))
                result["rows"].append([second,name,day,ident,recorded,score])
            result["species"] = metadata(names)
        elif view == "register":
            # A ranged register still needs all-time bounds for its date controls.
            # For All time, derive those bounds from the grouped rows already read.
            ranged = start is not None or end is not None
            bounds = (con.execute("SELECT count(*),min(d.detected_at),max(d.detected_at) "+birds, base_args).fetchone()
                      if ranged else None)
            sql = """SELECT l.scientific_name,count(*),min(d.detected_at),max(d.detected_at),max(d.confidence),
                     sum(CASE WHEN coalesce(d.clip_name,'')<>'' THEN 1 ELSE 0 END) """
            names = []
            for name,count,first,last,peak,recorded in con.execute(sql+qry+" GROUP BY l.scientific_name",args):
                names.append(name)
                result["entries"].append([name,{"count":count,"first":stamp(first,zone),"last":stamp(last,zone),
                                                "recorded":recorded,"maxConfidence":peak}])
            if not ranged:
                total = sum(entry["count"] for _, entry in result["entries"])
                first = min((entry["first"][0] for _, entry in result["entries"]), default=None)
                last = max((entry["last"][0] for _, entry in result["entries"]), default=None)
                result.update(total=total, first=first, last=last)
            else:
                total, first, last = bounds
                result.update(total=total, first=stamp(first,zone)[0] if first is not None else None,
                              last=stamp(last,zone)[0] if last is not None else None)
            result["species"] = metadata(names)
        else:
            sql = "SELECT d.id,d.detected_at,d.confidence,d.clip_name "+qry+""" AND l.scientific_name=?
                  AND coalesce(d.clip_name,'')<>'' ORDER BY d.confidence DESC,d.detected_at DESC,d.id DESC"""
            for ident,epoch,score,clip in con.execute(sql,[*args,params["species"]]):
                if media(clips,clip):
                    result["calls"].append({"at":stamp(epoch,zone),"confidence":score,"id":ident})
                if len(result["calls"]) == 5:
                    break
    result["state"] = "ready"
    return result


def recording_options(query):
    options = parse_qs(query, keep_blank_values=True, max_num_fields=3)
    if (options.keys() - {"playback", "spectrogram", "download"}
            or options.get("playback", ["original"]) not in (["original"], ["enhanced"])
            or options.get("spectrogram", ["1"]) != ["1"]
            or options.get("download", ["1"]) != ["1"]
            or ("download" in options and ("spectrogram" in options or options.get("playback") == ["enhanced"]))):
        raise ValueError("Choose playback, a spectrogram, or download the original clip.")
    return options.get("playback") == ["enhanced"], "spectrogram" in options, "download" in options


def read_clip(ident, db, clips, zone, *, source="station", microphone_name=None):
    """Read one detection by primary key without loading a day or changing data."""
    if not db.is_file():
        return None
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=.6)) as con:
        con.execute("PRAGMA query_only=ON")
        row = con.execute("SELECT d.id,l.scientific_name,d.detected_at,d.confidence,d.clip_name " +
                          BIRDS + " AND d.id=?", (ident,)).fetchone()
    if not row:
        return None
    ident, name, epoch, score, clip = row
    common, code = metadata([name])[name]
    at = datetime.fromtimestamp(epoch, zone).astimezone(zone)
    available = bool(media(clips, clip))
    base = "/api/activity" if source == "station" else "/api/microphones/" + source
    audio = base + "/recordings/" + str(ident) if available else None
    spectrum = None
    if audio:
        import station_mode
        if station_mode.read()["embedded"] is False:
            spectrum = audio + "?spectrogram=1&playback=original"
    shared_id = str(ident) if source == "station" else source + "/" + str(ident)
    return {"id": str(ident), "source": source, "scientific_name": name, "common_name": common,
            "guide_code": code, "detected_at": at.isoformat(timespec="seconds"), "date": at.date().isoformat(),
            "time": at.strftime("%H:%M:%S"), "zone": at.tzname(), "timezone": getattr(zone, "key", str(at.tzinfo)),
            "confidence": score, "station_name": os.environ.get("BIRD_ATLAS_STATION_NAME", "Bird Atlas station"),
            "microphone_name": microphone_name, "available": available, "audio_url": audio,
            "download_url": audio + "?download=1" if audio else None,
            "spectrogram_url": spectrum,
            "clip_url": "/clip.html?" + urlencode({"clip": shared_id})}


def recording_transform(enhanced, spectrum):
    if not enhanced and not spectrum:
        return None
    import playback
    if spectrum:
        return lambda source: playback.SPECTROGRAM_CACHE.open(source, enhanced=enhanced)
    return playback.CACHE.open


def serve_audio(handler, ident, db, clips, head=False, *, transform=None, download=False):
    if not db.is_file():
        return handler.send_error(404)
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=.6)) as con:
        row = con.execute("SELECT d.clip_name "+BIRDS+" AND d.id=?", (ident,)).fetchone()
    path = media(clips,row[0]) if row else None
    if not path:
        return handler.send_error(404)
    try:
        stream = transform(path) if transform else path.open("rb")
    except FileNotFoundError:
        return handler.send_error(404)
    with stream:
        size = os.fstat(stream.fileno()).st_size
        first, last = 0, size-1
        match = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})",handler.headers.get("Range",""))
        partial = match and any(match.groups())
        if partial:
            left, right = match.groups()
            first = int(left) if left else max(0,size-int(right))
            last = min(last,int(right)) if left and right else last
            if first > last:
                handler.send_response(416)
                handler.send_header("Content-Range",f"bytes */{size}")
                handler.end_headers()
                return
        length = last-first+1
        handler.send_response(206 if partial else 200)
        handler.send_header("Content-Type",mimetypes.guess_type(stream.name)[0] or "application/octet-stream")
        handler.send_header("X-Content-Type-Options","nosniff")
        handler.send_header("Content-Length",str(length))
        handler.send_header("Accept-Ranges","bytes")
        handler.send_header("Cache-Control","private, no-store")
        if download:
            filename = re.sub(r"[^A-Za-z0-9._-]", "-", path.name)[-160:]
            handler.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
        if partial:
            handler.send_header("Content-Range",f"bytes {first}-{last}/{size}")
        handler.end_headers()
        if not head and length:
            try:
                handler.connection.sendfile(stream,offset=first,count=length)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass


def revision(db, url, now):
    # WAL commits can leave the main file untouched. A fresh minute also checks
    # files removed by an external clip retention job and advances the local day.
    parts = [str(db), url.geturl(), now.isoformat(timespec="minutes")]
    for path in (db, db.with_name(db.name + "-wal")):
        try:
            st = path.stat()
            parts.extend((st.st_ino, st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            parts.append(None)
    return '"' + blake2s(repr(parts).encode(), digest_size=12).hexdigest() + '"'


def send_activity(handler, status, tag, payload=None):
    handler.send_response(status)
    handler.send_header("Cache-Control", "private, no-cache")
    handler.send_header("ETag", tag)
    if payload is not None:
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    if payload is not None:
        handler.wfile.write(payload)


def serve(handler, url):
    db, clips = paths()
    try:
        clip = re.fullmatch(r"/api/activity/clips/([0-9]{1,18})", url.path)
        if clip:
            if url.query:
                raise ValueError("Clip metadata does not take query parameters.")
            region_zone = os.environ.get("BIRD_ATLAS_TIMEZONE")
            zone = ZoneInfo(region_zone) if region_zone else None
            result = read_clip(int(clip[1]), db, clips, zone)
            if result is None:
                return handler.send_error(404)
            payload = json.dumps(result, allow_nan=False).encode()
            return send_activity(handler, 200, revision(db, url, datetime.now(zone)), payload)
        match = re.fullmatch(r"/api/activity/recordings/([0-9]{1,18})",url.path)
        if match:
            enhanced, spectrum, download = recording_options(url.query)
            if enhanced or spectrum:
                import station_mode
                if station_mode.read()["embedded"]:
                    return handler.send(409, "application/json", b'{"error":"Enhanced playback and web spectrograms are disabled in embedded mode."}')
            transform = recording_transform(enhanced, spectrum)
            return serve_audio(handler,int(match[1]),db,clips,handler.command=="HEAD", transform=transform, download=download)
        view = url.path.removeprefix("/api/activity/")
        if view not in {"day","register","calls"}:
            return handler.send_error(404)
        params = {k:v[-1] for k,v in parse_qs(url.query,max_num_fields=4).items()}
        region_zone = os.environ.get("BIRD_ATLAS_TIMEZONE")
        zone = ZoneInfo(region_zone) if region_zone else None
        now = datetime.now(zone)
        tag = revision(db, url, now)
        if handler.headers.get("If-None-Match") == tag:
            return send_activity(handler, 304, tag)
        result = read_activity(view, params, db, clips, zone, now)
        send_activity(handler, 200, tag, json.dumps(result, allow_nan=False).encode())
    except (ValueError, OverflowError):
        handler.send(400,"application/json",b'{"error":"Invalid activity request."}')
    except (OSError, sqlite3.Error, KeyError, RuntimeError):
        handler.send(503,"application/json",b'{"error":"The recorder database or station configuration is unavailable."}')
