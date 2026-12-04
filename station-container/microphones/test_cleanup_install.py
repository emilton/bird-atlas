"""Exercise installer lock boundaries and transactional cleanup-script updates."""
from contextlib import redirect_stdout
import fcntl
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("cleanup_install_test_subject", HERE / "install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
REAL_RUN = subprocess.run
REAL_FLOCK = fcntl.flock


class CleanupInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home"
        self.base = self.home / ".local/share/bird-atlas-container"
        self.root = self.home / ".local/share/bird-atlas-microphones"
        self.bundle = Path(temporary.name) / "bundle"
        self.target = self.home / ".local/bin/bird-atlas-release-retention.py"
        self.child_log = Path(temporary.name) / "cleanup-child.json"
        for directory in (self.base, self.root, self.bundle, self.target.parent):
            directory.mkdir(parents=True, exist_ok=True)
        self.locks = (self.base / ".home-release.lock", self.root / ".install.lock")
        for lock in self.locks:
            lock.touch()
        for name, value in (("HOME", self.home), ("BASE", self.base), ("ROOT", self.root), ("HERE", self.bundle)):
            replacement = patch.object(installer, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.new_script = ("import fcntl,json,sys\nfrom pathlib import Path\n"
                           "for name in " + repr([str(lock) for lock in self.locks]) + ":\n"
                           "    with open(name,'a') as lock:\n"
                           "        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
                           "Path(" + repr(str(self.child_log)) + ").write_text(json.dumps({'args':sys.argv[1:],'locks_free':True}))\n").encode()
        (self.bundle / "release_retention.py").write_bytes(self.new_script)
        self.old_script = b"# Previous verified release cleanup\n"
        self.target.write_bytes(self.old_script)
        self.target.chmod(0o640)
        self.older = self.base / "backups/home-site-before-older/previous.json"
        self.latest = self.base / "backups/home-site-before-latest/previous.json"
        for index, record in enumerate((self.older, self.latest)):
            record.parent.mkdir(parents=True)
            record.write_bytes(b'{ "verifiedAt": "2026-12-04T10:00:00Z", "previous": "verified-release" }\n')
            at = (1_700_000_000 + index) * 1_000_000_000
            os.utime(record, ns=(at, at))

    def locked(self, path):
        """Probe from another interpreter rather than mocking flock semantics."""
        code = ("import fcntl,sys\n"
                "with open(sys.argv[1],'a') as lock:\n"
                "    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
                "    except BlockingIOError: sys.exit(23)\n")
        result = REAL_RUN([sys.executable, "-B", "-c", code, str(path)], capture_output=True, timeout=5)
        self.assertIn(result.returncode, (0, 23), result.stderr.decode())
        return result.returncode == 23

    def assert_locks(self, held):
        for lock in self.locks:
            self.assertEqual(self.locked(lock), held, str(lock))

    def files(self):
        return {str(path.relative_to(self.home)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_mtime_ns)
                for path in self.home.rglob("*") if path.is_file()}

    def backups(self):
        return list((self.base / "backups").glob("release-retention-before-*"))

    def test_cli_installs_and_syncs_under_ordered_real_locks_then_runs_child_after_unlock(self):
        order, actions = [], []
        sync = installer.install_release_cleanup

        def flock(handle, operation):
            order.append(Path(handle.name))
            return REAL_FLOCK(handle, operation)

        def install():
            self.assert_locks(True)
            self.assertEqual(self.target.read_bytes(), self.old_script)
            actions.append("install-verified")

        def update():
            self.assert_locks(True)
            self.assertEqual(actions, ["install-verified"])
            actions.append("cleanup-synced")
            return sync()

        with patch.object(installer, "install", side_effect=install), \
                patch.object(installer, "install_release_cleanup", side_effect=update), \
                patch.object(installer, "verify", side_effect=AssertionError("unexpected check")), \
                patch.object(installer.fcntl, "flock", side_effect=flock), redirect_stdout(io.StringIO()):
            installer.main([])
        self.assertEqual(order, list(self.locks))
        self.assertEqual(actions, ["install-verified", "cleanup-synced"])
        child = json.loads(self.child_log.read_text())
        self.assertTrue(child["locks_free"])
        self.assertEqual(child["args"], ["--apply", "--grace-hours", "0", "--wait-lock", "30"])
        self.assert_locks(False)

    def test_check_only_verifies_under_real_locks_without_changing_cleanup_or_backups(self):
        before = self.files()

        def verify():
            self.assert_locks(True)
            return "checked-revision"

        with patch.object(installer, "verify", side_effect=verify) as checked, \
                patch.object(installer, "install") as install, \
                patch.object(installer, "install_release_cleanup") as sync, \
                patch.object(installer, "run_release_cleanup") as cleanup, redirect_stdout(io.StringIO()):
            installer.main(["--check"])
        checked.assert_called_once_with()
        install.assert_not_called()
        sync.assert_not_called()
        cleanup.assert_not_called()
        self.assertEqual(self.files(), before)
        self.assert_locks(False)

    def test_failed_install_never_updates_or_invokes_cleanup_and_releases_both_locks(self):
        before = self.files()

        def failed_install():
            self.assert_locks(True)
            raise RuntimeError("health verification failed")

        with patch.object(installer, "install", side_effect=failed_install), \
                patch.object(installer, "install_release_cleanup") as sync, \
                patch.object(installer, "run_release_cleanup") as cleanup:
            with self.assertRaisesRegex(RuntimeError, "health verification failed"):
                installer.main([])
        sync.assert_not_called()
        cleanup.assert_not_called()
        self.assertEqual(self.files(), before)
        self.assert_locks(False)

    def test_cleanup_sync_preserves_old_bytes_mode_and_latest_rollback_pointer_then_is_idempotent(self):
        older = self.older.read_bytes()
        latest = json.loads(self.latest.read_text())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(installer.install_release_cleanup(), self.target)
        self.assertEqual(self.target.read_bytes(), self.new_script)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o755)
        self.assertEqual(len(self.backups()), 1)
        backup = self.backups()[0]
        restore = json.loads((backup / "previous.json").read_text())
        self.assertEqual(restore, {"script":str(self.target), "previous":str(backup / "previous.py"),
                                   "mode":0o640, "sha256":sha256(self.new_script).hexdigest()})
        self.assertEqual((backup / "previous.py").read_bytes(), self.old_script)
        self.assertIn(".home-release.lock", (backup / "RESTORE.txt").read_text())
        self.assertEqual(json.loads(self.latest.read_text()), {**latest, "releaseRetentionScript":str(backup / "previous.json")})
        self.assertEqual(self.older.read_bytes(), older)
        before = self.files()
        with patch.object(installer, "atomic", side_effect=AssertionError("identical bytes must not be rewritten")):
            self.assertEqual(installer.install_release_cleanup(), self.target)
        self.assertEqual(self.files(), before)
        self.assertEqual(len(self.backups()), 1)

    def test_first_script_install_records_absent_previous_script(self):
        self.target.unlink()
        with redirect_stdout(io.StringIO()):
            installer.install_release_cleanup()
        backup = self.backups()[0]
        restore = json.loads((backup / "previous.json").read_text())
        self.assertIsNone(restore["previous"])
        self.assertIsNone(restore["mode"])
        self.assertFalse((backup / "previous.py").exists())
        self.assertEqual(self.target.read_bytes(), self.new_script)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o755)

    def test_metadata_update_failure_restores_exact_script_and_metadata_even_after_replace(self):
        atomic = installer.atomic
        for previous in (self.old_script, None):
            with self.subTest(previous=previous is not None):
                if previous is None:
                    self.target.unlink(missing_ok=True)
                else:
                    self.target.write_bytes(previous)
                    self.target.chmod(0o640)
                metadata = self.latest.read_bytes()
                failed = False

                def fail_after_metadata_replace(path, data):
                    nonlocal failed
                    atomic(path, data)
                    if path == self.latest and not failed:
                        failed = True
                        raise OSError("metadata update failed after replace")

                with patch.object(installer, "atomic", side_effect=fail_after_metadata_replace):
                    with self.assertRaisesRegex(OSError, "metadata update failed"):
                        installer.install_release_cleanup()
                self.assertTrue(failed)
                self.assertEqual(self.latest.read_bytes(), metadata)
                if previous is None:
                    self.assertFalse(self.target.exists())
                else:
                    self.assertEqual(self.target.read_bytes(), previous)
                    self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)

    def test_permission_failure_restores_original_script_and_does_not_publish_new_pointer(self):
        chmod = Path.chmod
        metadata = self.latest.read_bytes()
        failed = False

        def fail_new_executable(path, mode, *args, **kwargs):
            nonlocal failed
            if path == self.target and mode == 0o755 and not failed:
                failed = True
                raise OSError("cannot change cleanup permissions")
            return chmod(path, mode, *args, **kwargs)

        with patch.object(Path, "chmod", fail_new_executable):
            with self.assertRaisesRegex(OSError, "cleanup permissions"):
                installer.install_release_cleanup()
        self.assertTrue(failed)
        self.assertEqual(self.target.read_bytes(), self.old_script)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual(self.latest.read_bytes(), metadata)

    def test_real_cleanup_child_errors_propagate_instead_of_becoming_a_success(self):
        self.target.write_text("import sys\nsys.exit(7)\n")
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            installer.run_release_cleanup(self.target)
        self.assertEqual(failure.exception.returncode, 7)
        self.assertEqual(failure.exception.cmd[-5:], ["--apply", "--grace-hours", "0", "--wait-lock", "30"])


if __name__ == "__main__":
    unittest.main()
