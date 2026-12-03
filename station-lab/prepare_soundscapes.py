"""Prepare an annotated hour of Cornell Sapsucker Woods soundscapes (Zenodo v2)."""
import collections
import concurrent.futures
import csv
import datetime
import hashlib
import io
import json
import pathlib
import re
import shutil
import struct
import subprocess
import wave
import zipfile
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CACHE = ROOT / "station-lab/.cache/sapsucker"
OUT = ROOT / "output/pi-hour-soundscapes"
DOI = "https://doi.org/10.5281/zenodo.7079380"
BASE = "https://zenodo.org/records/7079380/files/"
ARCHIVE = "soundscape_data.zip"
ARCHIVE_SIZE = 27762497845
HASHES = {"species.csv": "ab7dd85025230327deb7cf3eef0282cb",
          "annotations.csv": "517eb9700f88ec9ac054a8aec7c805ec"}
RECORDINGS = ("SSW_234_20170708_080006Z.flac", "SSW_210_20170617_200020Z.flac",
              "SSW_268_20170819_110011Z.flac")
RATE = 48000
CREDIT = "Stefan Kahl, Russell Charif, and Holger Klinck, Cornell Lab of Ornithology"

def curl(url, dest, *args):
    subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                    "--connect-timeout", "20", "--max-time", "300", "--retry", "2",
                    *args, "-o", str(dest), url], check=True)

def interval(first, last, dest):
    header = dest.with_suffix(".headers")
    curl(BASE + ARCHIVE + "?download=1", dest, "-D", str(header), "--range", f"{first}-{last}",
         "--max-filesize", str(last-first+1))
    ranges = re.findall(r"(?im)^content-range:\s*bytes (\d+)-(\d+)/(\d+)", header.read_text())
    if not ranges or tuple(map(int, ranges[-1])) != (first, last, ARCHIVE_SIZE) or dest.stat().st_size != last-first+1:
        raise ValueError(f"Incorrect HTTP range for {dest.name}")

def metadata():
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, expected in HASHES.items():
        path = CACHE / name
        if not path.exists() or hashlib.md5(path.read_bytes()).hexdigest() != expected:
            curl(BASE+name+"?download=1", path)
        if hashlib.md5(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Incorrect official MD5 for {name}")
    tail_path = CACHE / "tail.bin"
    if not tail_path.exists():
        interval(ARCHIVE_SIZE-65536, ARCHIVE_SIZE-1, tail_path)
    tail = tail_path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(tail)) as index:
        members = [index.getinfo(name) for name in RECORDINGS]
    return members, ARCHIVE_SIZE - len(tail)

def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

def acquire(info, correction):
    name = info.filename
    path = CACHE / name
    first = info.header_offset + correction
    if not path.is_file() or path.stat().st_size != info.file_size or zlib.crc32(path.read_bytes()) != info.CRC:
        entry = path.with_suffix(".zipmember")
        # Reserve room after this member for its variable-length filename/extra header.
        end = first + info.compress_size + 4095
        print(f"Downloading {name} ({info.compress_size//1000000} MB)", flush=True)
        interval(first, end, entry)
        with entry.open("rb") as stream:
            header = stream.read(30)
            if header[:4] != b"PK\x03\x04" or struct.unpack_from("<H", header, 8)[0] != zipfile.ZIP_DEFLATED:
                raise ValueError(f"Invalid ZIP member {name}")
            length, extra = struct.unpack_from("<HH", header, 26)
            if stream.read(length).decode() != name:
                raise ValueError("Wrong ZIP filename")
            stream.read(extra)
            decoder = zlib.decompressobj(-15)
            remaining = info.compress_size
            partial = path.with_suffix(".part")
            crc = 0
            with partial.open("wb") as out:
                while remaining:
                    block = stream.read(min(1024*1024, remaining))
                    if not block:
                        raise EOFError(name)
                    remaining -= len(block)
                    decoded = decoder.decompress(block)
                    out.write(decoded)
                    crc = zlib.crc32(decoded, crc)
                if decoder.flush() or not decoder.eof:
                    raise ValueError(f"Incomplete deflate stream for {name}")
            if crc != info.CRC or partial.stat().st_size != info.file_size:
                raise ValueError(f"Invalid CRC or size for {name}")
            partial.replace(path)
        entry.unlink()
    print(f"Verified {name} against ZIP CRC", flush=True)
    return path

def pcm(path):
    target = path.with_suffix(".wav")
    if not target.exists():
        temporary = path.with_suffix(".tmp.wav")
        if shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(path), "-ac", "1",
                            "-ar", str(RATE), "-c:a", "pcm_s16le", str(temporary)], check=True)
        else:
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@48000", "-c", "1",
                            str(path), str(temporary)], check=True)
        temporary.replace(target)
    # Core Audio emits WAVE_FORMAT_EXTENSIBLE even for mono integer PCM.
    # Mark our cached conversion as PCM for Python versions before 3.12.
    with target.open("r+b") as stream:
        header = stream.read(60)
        if header[:4] == b"RIFF" and header[8:16] == b"WAVEfmt " and header[20:22] == b"\xfe\xff":
            subtype = bytes.fromhex("0100000000001000800000aa00389b71")
            if header[44:60] != subtype or header[38:40] != b"\x10\0":
                raise ValueError("Expected 16-bit integer PCM")
            stream.seek(20)
            stream.write(b"\x01\0")
    return target

def build():
    infos, correction = metadata()
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        paths = list(pool.map(lambda info: acquire(info, correction), infos))
    with (CACHE/"species.csv").open() as stream:
        species = {r["Species eBird Code"]: r["Scientific Name"] for r in csv.DictReader(stream)}
    by_file = collections.defaultdict(list)
    with (CACHE/"annotations.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["Filename"] in RECORDINGS:
                by_file[row["Filename"]].append(row)
    OUT.mkdir(parents=True, exist_ok=True)
    items = []
    for index, path in enumerate(paths):
        name = path.name
        date, time = name.split("_")[2:]
        timestamp = datetime.datetime.strptime(date+time,"%Y%m%d%H%M%SZ.flac").replace(tzinfo=datetime.timezone.utc)
        with wave.open(str(pcm(path))) as recording:
            if (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()) != (RATE, 1, 2):
                raise ValueError(f"Unexpected audio format in {name}")
            for block in range(20):
                # Rotate sampling position within each three-minute stratum.
                start = 60 * (block*3 + (block+index)%3)
                seq = 1 + block*len(paths) + index
                stem = f"{seq:02d}-{name[:7].lower()}-m{start//60:02d}"
                wav = OUT / (stem+".wav")
                recording.setpos(start*RATE)
                frames = recording.readframes(60*RATE)
                if len(frames) != 2*60*RATE:
                    raise ValueError(f"Short clip {stem}")
                with wave.open(str(wav),"wb") as clip:
                    clip.setparams((1,2,RATE,0,"NONE","not compressed"))
                    clip.writeframes(frames)
                annotations = []
                unknown = False
                for a in by_file[name]:
                    lo=max(start,float(a["Start Time (s)"]))
                    hi=min(start+60,float(a["End Time (s)"]))
                    if lo>=hi:
                        continue
                    code = a["Species eBird Code"]
                    if code == "????":
                        unknown=True
                    else:
                        annotations.append({"start_s":round(lo-start,3),"end_s":round(hi-start,3),"species":species[code],"code":code})
                items.append({"id":stem,"file":wav.name,"seconds":60,"source_file":name,"start_s":start,
                              "recorded_utc":(timestamp+datetime.timedelta(seconds=start)).isoformat(),
                              "expected_species":sorted({a["species"] for a in annotations}),
                              "unknown_labels_present":unknown,"sha256":checksum(wav),
                              "annotations":sorted(annotations,key=lambda x:x["start_s"])})
    items.sort(key=lambda x:x["id"])
    manifest={"source":DOI,"credit":CREDIT,"license":"CC BY 4.0","license_url":"https://creativecommons.org/licenses/by/4.0/",
              "modifications":"Selected nonoverlapping 60-second excerpts and resampled original 32 kHz mono to 48 kHz 16-bit mono PCM.",
              "source_sha256":{path.name:checksum(path) for path in paths},"clips":items}
    partial = OUT/"manifest.json.tmp"
    partial.write_text(json.dumps(manifest,indent=2)+"\n")
    partial.replace(OUT/"manifest.json")
    print(f"{len(items)} distinct clips, {sum(x['seconds'] for x in items)} seconds, {len({s for x in items for s in x['expected_species']})} annotated species", flush=True)

if __name__ == "__main__":
    build()
