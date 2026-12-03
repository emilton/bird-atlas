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
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from retention import clip_path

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


def read_activity(view, params, db, clips, zone, now=None):
    now = now or datetime.now(zone)
    today = now.date()
    start = day_param(params["from"]) if "from" in params else None
    end = day_param(params["to"]) if "to" in params else None
    if start and end and start > end:
        raise ValueError("The start date must precede the end date.")
    result = {"source":"station", "state":"waiting", "date":today.isoformat(),
              "zone":now.astimezone(zone).tzname(), "species":{}}
    if view == "day":
        result["rows"] = []
        start = end = today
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
    qry, args = BIRDS, []
    if start:
        qry += " AND d.detected_at >= ?"
        args.append(midnight(start, zone))
    if end and end < date.max:
        qry += " AND d.detected_at < ?"
        args.append(midnight(end + timedelta(days=1), zone))
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=.6)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        if view == "day":
            sql = "SELECT d.id,l.scientific_name,d.detected_at,d.confidence,d.clip_name "+qry+" ORDER BY d.detected_at DESC,d.id DESC"
            names = set()
            for ident, name, epoch, score, clip in con.execute(sql,args):
                day, second = stamp(epoch, zone)
                names.add(name)
                result["rows"].append([second,name,day,ident,bool(media(clips,clip)),score])
            result["species"] = metadata(names)
        elif view == "register":
            total, first, last = con.execute("SELECT count(*),min(d.detected_at),max(d.detected_at) "+BIRDS).fetchone()
            result.update(total=total, first=stamp(first,zone)[0] if first is not None else None,
                          last=stamp(last,zone)[0] if last is not None else None)
            sql = """SELECT l.scientific_name,count(*),min(d.detected_at),max(d.detected_at),max(d.confidence),
                     sum(CASE WHEN coalesce(d.clip_name,'')<>'' THEN 1 ELSE 0 END) """
            names = []
            for name,count,first,last,peak,recorded in con.execute(sql+qry+" GROUP BY l.scientific_name",args):
                names.append(name)
                result["entries"].append([name,{"count":count,"first":stamp(first,zone),"last":stamp(last,zone),
                                                "recorded":recorded,"maxConfidence":peak}])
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


def serve_audio(handler, ident, db, clips, head=False):
    if not db.is_file():
        return handler.send_error(404)
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=.6)) as con:
        row = con.execute("SELECT d.clip_name "+BIRDS+" AND d.id=?", (ident,)).fetchone()
    path = media(clips,row[0]) if row else None
    if not path:
        return handler.send_error(404)
    try:
        stream = path.open("rb")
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
        handler.send_header("Content-Type",mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        handler.send_header("X-Content-Type-Options","nosniff")
        handler.send_header("Content-Length",str(length))
        handler.send_header("Accept-Ranges","bytes")
        handler.send_header("Cache-Control","private, no-store")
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
        match = re.fullmatch(r"/api/activity/recordings/([0-9]{1,18})",url.path)
        if match:
            return serve_audio(handler,int(match[1]),db,clips,handler.command=="HEAD")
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
    except (OSError, sqlite3.Error, KeyError):
        handler.send(503,"application/json",b'{"error":"The recorder database or station configuration is unavailable."}')
