"""Verify release retention and rollback without changing station services."""
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("pi_site_install", Path(__file__).with_name("install.py"))
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def exercise(self, healthy):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            base = home / "releases"
            for name in ("previous", "obsolete"):
                (base / name / "site").mkdir(parents=True)
                (base / name / "server.py").write_text("old")
            (base / "current").symlink_to(base / "previous")
            kit = home / "birdnet-pi-test"
            kit.mkdir()
            (kit / "detector_settings.py").touch()
            drop = home / "settings.conf"
            drop.write_text(installer.CONFIG)
            bundle = home / "new.pyz"
            with ZipFile(bundle, "w") as archive:
                archive.writestr("server.py", "new")
                archive.writestr("portal_priority.py", "new")
                archive.writestr("portal_presence.py", "new")
                archive.writestr("bird-atlas-portal-priority@.service", "new")
                archive.writestr("site/atlas/index.html", "<html>new</html>")
            release = base / sha256(bundle.read_bytes()).hexdigest()[:16]
            @contextmanager
            def response(url, **kwargs):
                class Reply:
                    headers = {"ETag": '"' + (release.name if healthy else "wrong") + '-1"'}
                    def read(self):
                        return b'{"source":"station","state":"waiting"}'
                yield Reply()
            with patch.object(installer, "BASE", base), patch.object(installer, "DROP", drop), \
                 patch.object(Path, "home", return_value=home), \
                 patch.object(installer.subprocess, "check_output", return_value="loaded"), \
                 patch.object(installer, "reload_service"), patch.object(installer, "urlopen", response), \
                 patch.object(installer.time, "sleep"), \
                 patch.object(installer, "native_priority", return_value=base/'native-backup') as native, \
                 patch.object(installer, "restore_native_priority") as restore_native:
                if healthy:
                    installer.install(bundle)
                    self.assertEqual((base / "current").resolve(), release)
                    self.assertTrue((base / "previous").is_dir())
                    self.assertFalse((base / "obsolete").exists())
                    metadata = json.loads(next(base.glob("backups/*/previous.json")).read_text())
                    self.assertTrue(metadata["verified"])
                    native.assert_called_once()
                    restore_native.assert_not_called()
                else:
                    with self.assertRaisesRegex(RuntimeError, "did not serve"):
                        installer.install(bundle)
                    self.assertEqual((base / "current").resolve(), base / "previous")
                    self.assertTrue((base / "obsolete").exists())
                    restore_native.assert_called_once_with(release, base/'native-backup')

    def test_verified_deployment_keeps_previous_release(self):
        self.exercise(True)

    def test_failed_deployment_restores_previous_before_cleanup(self):
        self.exercise(False)

    def test_reload_refreshes_an_installed_wlan_wrapper_and_skips_an_absent_one(self):
        for installed in (True, False):
            with self.subTest(installed=installed), \
                 patch.object(Path, 'is_file', return_value=True), \
                 patch.object(Path, 'read_bytes', return_value=b'Raspberry Pi Zero 2 W'), \
                 patch('pwd.getpwuid') as account, \
                 patch.object(installer.subprocess, 'check_output', return_value='loaded' if installed else 'not-found'), \
                 patch.object(installer.subprocess, 'run') as run:
                account.return_value.pw_name = 'birdnet'
                installer.reload_service()
                calls = [args.args[0] for args in run.call_args_list]
                self.assertIn(['systemctl', '--user', 'restart', installer.SERVICE], calls)
                self.assertEqual(['sudo', '-n', 'systemctl', 'try-restart',
                                  'bird-atlas-wlan@birdnet.service'] in calls, installed)


if __name__ == "__main__":
    unittest.main()
