"""Online control requests reuse the saved password; proxy headers alone do not authorize them."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parents[1] / "station-lab/pi-kit"))
spec = importlib.util.spec_from_file_location("online_microphones", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


@unittest.skipUnless(hasattr(hashlib, "scrypt"), "OpenSSL scrypt required")
class OnlineControls(unittest.TestCase):
    def test_saved_password_is_required_even_with_a_trusted_proxy_header(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            salt = bytes(range(16))
            digest = hashlib.scrypt(b"test password", salt=salt, n=16384, r=8, p=1, dklen=32)
            (root / "settings-password.scrypt").write_text(salt.hex() + ":" + digest.hex())
            headers = {"X-Atlas-Public": "1", "Origin": server.detector_settings.DASHBOARD}
            with patch.object(server.detector_settings, "location", return_value=root / "detector.json"):
                self.assertEqual(server.public_authorization(headers)[0], 401)
                headers["X-Bird-Atlas-Password"] = base64.b64encode(b"wrong").decode()
                self.assertEqual(server.public_authorization(headers)[0], 401)
                headers["X-Bird-Atlas-Password"] = base64.b64encode(b"test password").decode()
                self.assertIsNone(server.public_authorization(headers))
                self.assertEqual(server.public_authorization({**headers, "Origin": "https://elsewhere.example"})[0], 403)
                self.assertEqual(server.public_authorization({**headers, "X-Atlas-Public": ""})[0], 403)
                (root / "settings-password.scrypt").unlink()
                self.assertEqual(server.public_authorization(headers)[0], 503)


if __name__ == "__main__":
    unittest.main()
