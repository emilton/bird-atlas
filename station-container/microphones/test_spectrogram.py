"""Check spectral axes, clip identity, bounded reuse and original preservation."""
from array import array
from hashlib import sha256
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

import playback


class SpectrogramTests(unittest.TestCase):
    def test_cache_tracks_source_and_listening_mode_and_refuses_embedded(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.wav"
            source.write_bytes(b"original")
            enhanced = Path(temp) / "enhanced.wav"
            enhanced.write_bytes(b"enhanced")
            before = source.stat().st_mtime_ns
            cache = playback.SpectrogramCache()
            def render(src, dest):
                dest.write_bytes(src.read_bytes() + b" spectrum")
            with patch.object(playback, "render_spectrogram", side_effect=render) as make, \
                    patch.object(playback.CACHE, "open", side_effect=lambda _: enhanced.open("rb")) as enhance:
                for _ in range(2):
                    with cache.open(source) as result:
                        self.assertEqual(result.read(), b"original spectrum")
                self.assertEqual(make.call_count, 1)
                enhance.assert_not_called()
                with cache.open(source, enhanced=True) as result:
                    self.assertEqual(result.read(), b"enhanced spectrum")
                self.assertEqual(make.call_count, 2)
                self.assertEqual((source.read_bytes(), source.stat().st_mtime_ns), (b"original", before))
                source.write_bytes(b"replacement")
                cache.open(source).close()
                self.assertEqual(make.call_count, 3)
                with patch.object(playback.DISABLED, "is_set", return_value=True):
                    self.assertRaises(RuntimeError, cache.open, source)
                self.assertEqual(make.call_count, 3)
                source.unlink()
                self.assertRaises(FileNotFoundError, cache.open, source)
            cache.directory.cleanup()

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_tones_occupy_correct_frequency_and_time_and_silence_is_white(self):
        rate = 16000
        samples = array("h", (int(2000 * math.sin(2 * math.pi * (1000 if n < rate else 4000) * n / rate))
                              for n in range(2 * rate)))
        with tempfile.TemporaryDirectory() as temp:
            source, image = Path(temp) / "source.wav", Path(temp) / "spectrum.png"
            def write(values):
                with wave.open(str(source), "wb") as wav:
                    wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                    wav.writeframes(values.tobytes())
            def pixels():
                playback.render_spectrogram(source, image)
                return subprocess.run(["ffmpeg", "-v", "error", "-i", str(image), "-f", "rawvideo",
                                       "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout
            write(samples)
            before = sha256(source.read_bytes()).hexdigest(), source.stat().st_mtime_ns
            data = pixels()
            width, height = playback.SPECTROGRAM_SIZE
            self.assertEqual(len(data), width * height)
            def ink(x0, x1, frequency):
                center = height - 1 - round(height * frequency / 8000)
                return sum(255 - data[y * width + x] for y in range(center-3, center+4)
                           for x in range(x0, x1))
            self.assertGreater(ink(25, 135, 1000), 5 * ink(185, 295, 1000))
            self.assertGreater(ink(185, 295, 4000), 5 * ink(25, 135, 4000))
            self.assertGreater(ink(25, 135, 1000), 1000)
            self.assertEqual((sha256(source.read_bytes()).hexdigest(), source.stat().st_mtime_ns), before)
            write(array("h", [0]) * (rate * 2))
            self.assertGreater(min(pixels()), 250)


if __name__ == "__main__":
    unittest.main()
