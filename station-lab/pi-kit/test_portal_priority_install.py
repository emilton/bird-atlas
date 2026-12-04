"""Check native controller installation/rollback with a fake systemd manager."""
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import portal_priority as priority


class InstallTests(unittest.TestCase):
    def exercise(self, *, existed=False, fail=False):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); source=root/'source'; source.mkdir()
            opt=root/'opt'; systemd=root/'systemd'; systemd.mkdir()
            for name in (*priority.FILES, priority.UNIT): (source/name).write_text('new '+name)
            targets=[*(opt/name for name in priority.FILES),systemd/priority.UNIT]
            if existed:
                opt.mkdir()
                for target in targets: target.write_text('old '+target.name)
            calls=[]; failed=False
            def run(args, **kwargs):
                nonlocal failed
                calls.append(args)
                if args[1] in ('is-active','is-enabled'):
                    return SimpleNamespace(returncode=0 if existed else 1, args=args)
                if fail and args[1:3]==['enable','--now'] and not failed:
                    failed=True; raise subprocess.CalledProcessError(1,args)
                return SimpleNamespace(returncode=0,args=args)
            backup=root/'backup'
            with patch.object(priority,'INSTALL',opt),patch.object(priority,'SYSTEMD',systemd), \
                    patch.object(priority.os,'geteuid',return_value=0),patch.object(priority.pwd,'getpwnam'), \
                    patch.object(priority.subprocess,'run',side_effect=run):
                if fail:
                    with self.assertRaises(subprocess.CalledProcessError):priority.install(source,backup,'test-user')
                else:
                    priority.install(source,backup,'test-user')
                    for target in targets:self.assertEqual(target.read_text(),'new '+target.name)
                    priority.restore(backup)
                for target in targets:
                    if existed:self.assertEqual(target.read_text(),'old '+target.name)
                    else:self.assertFalse(target.exists())
                metadata=json.loads((backup/'previous.json').read_text())
                self.assertEqual(metadata['enabled'],existed);self.assertEqual(metadata['active'],existed)
                if existed:self.assertIn(['systemctl','start','bird-atlas-portal-priority@test-user.service'],calls)

    def test_first_install_and_rollback_remove_new_files(self):self.exercise()
    def test_upgrade_and_rollback_restore_exact_previous_files_and_state(self):self.exercise(existed=True)
    def test_failed_first_activation_rolls_back(self):self.exercise(fail=True)
    def test_failed_upgrade_rolls_back(self):self.exercise(existed=True,fail=True)


if __name__=='__main__':unittest.main()
