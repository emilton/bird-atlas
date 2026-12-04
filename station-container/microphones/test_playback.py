"""Verify listening copies, range seeking, source isolation and untouched originals."""
from array import array
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import importlib.util
import math
from pathlib import Path
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parents[1] / "station-lab/pi-kit"))
import playback
from station_activity import serve_audio, serve as serve_activity
import station_activity

spec = importlib.util.spec_from_file_location("microphone_playback_server", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class Request(server.Handler):
    def __init__(self, path="", method="GET", span=None):
        self.path, self.command = path, method
        self.headers = {"Range": span} if span else {}
        self.response_headers = {}
        self.wfile = BytesIO()
        self.connection = self

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.response_headers[key] = value

    def end_headers(self):
        pass

    def send_error(self, status, *args):
        self.status = status

    def send(self, status, mime, data):
        self.status = status
        self.response_headers["Content-Type"] = mime
        self.wfile.write(data)

    def sendfile(self, stream, offset, count):
        stream.seek(offset)
        self.wfile.write(stream.read(count))


class PlaybackTests(unittest.TestCase):
    def test_download_streams_the_original_in_embedded_mode_on_both_routes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "clips").mkdir()
            clip = root / 'clips/bird-call.wav'
            clip.write_bytes(b"untouched original audio")
            with closing(sqlite3.connect(root / "observations.db")) as db:
                db.executescript("""
                    CREATE TABLE detections(id, label_id, clip_name);
                    CREATE TABLE labels(id, scientific_name, label_type_id, taxonomic_class_id);
                    CREATE TABLE label_types(id, name); CREATE TABLE taxonomic_classes(id, name);
                    INSERT INTO detections VALUES(42,1,'bird-call.wav');
                    INSERT INTO labels VALUES(1,'Bird',1,1);
                    INSERT INTO label_types VALUES(1,'species');
                    INSERT INTO taxonomic_classes VALUES(1,'Aves');
                """)
            with patch.object(server, "load", return_value={"primary": {}}), \
                    patch.object(server, "root_for", return_value=root), \
                    patch.object(station_activity, "paths", return_value=(root / "observations.db", root / "clips")), \
                    patch.object(server.station_mode, "read", return_value={"embedded": True}), \
                    patch.object(playback.CACHE, "open") as enhance:
                for base, dispatch in (("/api/microphones/primary/recordings/42", lambda r: r.do_GET()),
                                       ("/api/activity/recordings/42", lambda r: serve_activity(r, urlsplit(r.path)))):
                    request = Request(base + "?download=1")
                    dispatch(request)
                    self.assertEqual((request.status, request.wfile.getvalue()), (200, clip.read_bytes()))
                    self.assertEqual(request.response_headers["Content-Disposition"], 'attachment; filename="bird-call.wav"')
                    for suffix in ("download=0", "download=1&download=1", "download=1&playback=enhanced", "download=1&spectrogram=1"):
                        bad = Request(base + "?" + suffix)
                        dispatch(bad)
                        self.assertEqual(bad.status, 400, suffix)
                enhance.assert_not_called()

    def test_spectrogram_routes_use_requested_audio_variant_and_reject_embedded(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "clips").mkdir()
            (root / "clips/clip.wav").write_bytes(b"original audio")
            with closing(sqlite3.connect(root / "observations.db")) as db:
                db.executescript("""
                    CREATE TABLE detections(id, label_id, clip_name);
                    CREATE TABLE labels(id, scientific_name, label_type_id, taxonomic_class_id);
                    CREATE TABLE label_types(id, name); CREATE TABLE taxonomic_classes(id, name);
                    INSERT INTO detections VALUES(42,1,'clip.wav');
                    INSERT INTO labels VALUES(1,'Bird',1,1);
                    INSERT INTO label_types VALUES(1,'species');
                    INSERT INTO taxonomic_classes VALUES(1,'Aves');
                """)
            image = root / "spectrum.png"
            image.write_bytes(b'\x89PNG\r\n\x1a\n' + b"image pixels")
            with patch.object(server, "load", return_value={"primary":{}}), \
                    patch.object(server, "root_for", return_value=root), \
                    patch.object(station_activity, "paths", return_value=(root / "observations.db", root / "clips")), \
                    patch.object(server.station_mode, "read", return_value={"embedded":False}) as mode, \
                    patch.object(playback.SPECTROGRAM_CACHE, "open", side_effect=lambda *args, **kw: image.open("rb")) as render:
                for base, dispatch in (("/api/microphones/primary/recordings/42", lambda r:r.do_GET()),
                                       ("/api/activity/recordings/42", lambda r:serve_activity(r, urlsplit(r.path)))):
                    for variant in ("original", "enhanced"):
                        request = Request(base + "?spectrogram=1&playback=" + variant)
                        dispatch(request)
                        self.assertEqual(request.status, 200)
                        self.assertEqual(request.response_headers["Content-Type"], "image/png")
                        self.assertEqual(request.wfile.getvalue(), image.read_bytes())
                        render.assert_called_with(root / "clips/clip.wav", enhanced=variant == "enhanced")
                    for query in ("spectrogram=0", "spectrogram=1&spectrogram=1", "spectrogram=1&playback=no", "other=1"):
                        request = Request(base + "?" + query)
                        dispatch(request)
                        self.assertEqual(request.status, 400)
                    mode.return_value = {"embedded":True}
                    render.reset_mock()
                    request = Request(base + "?spectrogram=1")
                    dispatch(request)
                    self.assertEqual(request.status, 409)
                    render.assert_not_called()
                    mode.return_value = {"embedded":False}

    def test_original_enhanced_and_ranges_use_the_requested_microphone(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            originals = {}
            for name in ("primary", "a" * 16):
                data = root / name
                (data / "clips").mkdir(parents=True)
                clip = data / "clips/original.wav"
                clip.write_bytes(name.encode() + b" original recording")
                originals[name] = clip.read_bytes()
                with closing(sqlite3.connect(data / "observations.db")) as db:
                    db.executescript("""
                        CREATE TABLE detections(id, label_id, clip_name);
                        CREATE TABLE labels(id, scientific_name, label_type_id, taxonomic_class_id);
                        CREATE TABLE label_types(id, name); CREATE TABLE taxonomic_classes(id, name);
                        INSERT INTO detections VALUES(42,1,'original.wav');
                        INSERT INTO labels VALUES(1,'Bird',1,1);
                        INSERT INTO label_types VALUES(1,'species');
                        INSERT INTO taxonomic_classes VALUES(1,'Aves');
                    """)
            derived = root / "enhanced.wav"
            derived.write_bytes(b"temporary enhanced audio")
            def transform(path):
                self.assertIn(path.parent.parent.name, originals)
                return derived.open("rb")
            config = {key: {} for key in originals}
            with patch.object(server, "load", return_value=config), patch.object(server, "root_for", side_effect=lambda key: root / key), \
                    patch.object(playback.CACHE, "open", side_effect=transform) as enhance:
                for name in originals:
                    base = f"/api/microphones/{name}/recordings/42"
                    original = Request(base)
                    original.do_GET()
                    self.assertEqual((original.status, original.wfile.getvalue()), (200, originals[name]))
                    enhance.assert_not_called()
                    partial = Request(base + "?playback=enhanced", span="bytes=2-8")
                    partial.do_GET()
                    self.assertEqual((partial.status, partial.wfile.getvalue()), (206, derived.read_bytes()[2:9]))
                    self.assertEqual(partial.response_headers["Content-Type"], "audio/x-wav")
                    head = Request(base + "?playback=enhanced", method="HEAD")
                    head.do_HEAD()
                    self.assertEqual(head.status, 200)
                    self.assertEqual(head.wfile.getvalue(), b"")
                    self.assertEqual(int(head.response_headers["Content-Length"]), derived.stat().st_size)
                    enhance.reset_mock()
                for suffix in ("?playback=unknown", "?playback=enhanced&playback=original"):
                    bad = Request(base + suffix)
                    bad.do_GET()
                    self.assertEqual(bad.status, 400)
                other = Request("/api/microphones/" + "b" * 16 + "/recordings/42?playback=enhanced")
                other.do_GET()
                self.assertEqual(other.status, 404)
                enhance.assert_not_called()
            for name, data in originals.items():
                self.assertEqual((root / name / "clips/original.wav").read_bytes(), data)

    def test_cache_reuses_copies_and_does_not_serve_a_deleted_original(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "original.wav"
            source.write_bytes(b"source")
            cache = playback.EnhancedCache()
            def render(src, dest):
                dest.write_bytes(b"enhanced")
            with patch.object(playback, "render", side_effect=render) as encode:
                for _ in range(2):
                    with cache.open(source) as result:
                        self.assertEqual(result.read(), b"enhanced")
                self.assertEqual(encode.call_count, 1)
                source.write_bytes(b"new source")
                cache.open(source).close()
                self.assertEqual(encode.call_count, 2)
                source.unlink()
                self.assertRaises(FileNotFoundError, cache.open, source)
            cache.directory.cleanup()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_very_faint_calls_become_audible_and_silence_stays_silent(self):
        rate = 48000
        with tempfile.TemporaryDirectory() as temp:
            for silent in (False, True):
                source, dest = Path(temp) / "source.wav", Path(temp) / "enhanced.wav"
                samples = array("h", (0 if silent else int(32 * math.sin(2 * math.pi * 2000 * n / rate))
                                      for n in range(rate * 3)))
                with wave.open(str(source), "wb") as wav:
                    wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                    wav.writeframes(samples.tobytes())
                playback.render(source, dest)
                with wave.open(str(dest)) as wav:
                    enhanced = array("h", wav.readframes(wav.getnframes()))
                peak = max(abs(value) for value in enhanced)
                if silent:
                    self.assertEqual(peak, 0)
                else:
                    self.assertGreater(peak, 2000)
                    self.assertLess(peak, 32767)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_real_processing_reduces_rumble_preserves_bird_band_and_keeps_original(self):
        rate, seconds = 48000, 3
        rng = random.Random(4)
        samples = array("h", (int(32767 * (.018 * math.sin(2 * math.pi * 50 * n / rate) +
                            .006 * math.sin(2 * math.pi * 2000 * n / rate) + rng.uniform(-.001, .001)))
                              for n in range(rate * seconds)))
        with tempfile.TemporaryDirectory() as temp:
            source, dest = Path(temp) / "source.wav", Path(temp) / "enhanced.wav"
            with wave.open(str(source), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(samples.tobytes())
            before = (sha256(source.read_bytes()).hexdigest(), source.stat().st_mtime_ns)
            playback.render(source, dest)
            with wave.open(str(dest)) as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()), (1, rate, rate * seconds))
                enhanced = array("h", wav.readframes(wav.getnframes()))
            def band(data, frequency):
                # Ignore filter warmup and measure the two known narrow bands.
                return abs(sum(value * complex(math.cos(2 * math.pi * frequency * n / rate),
                                               math.sin(2 * math.pi * frequency * n / rate))
                               for n, value in enumerate(data[rate:])))
            before_ratio = band(samples, 2000) / band(samples, 50)
            after_ratio = band(enhanced, 2000) / band(enhanced, 50)
            self.assertGreater(20 * math.log10(after_ratio / before_ratio), 10)
            self.assertGreater(band(enhanced, 2000), band(samples, 2000))
            self.assertLess(max(abs(value) for value in enhanced), 32767)
            self.assertEqual((sha256(source.read_bytes()).hexdigest(), source.stat().st_mtime_ns), before)
            print("Rumble reduction relative to bird band: %.1f dB" % (20 * math.log10(after_ratio / before_ratio)))


if __name__ == "__main__":
    unittest.main()
