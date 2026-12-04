"""Exercise cleanup protection and real deployment-lock contention without Docker."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import release_retention as retention


CURRENT_IMAGE = 'sha256:' + '1' * 64
ROLLBACK_IMAGE = 'sha256:' + '2' * 64
RUNNING_IMAGE = 'sha256:' + '3' * 64
OLD_IMAGE = 'sha256:' + '4' * 64


class ReleaseRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'station'
        self.root.mkdir()
        self.current = self.release('release-current')
        self.rollback = self.release('release-rollback')
        self.obsolete = self.release('release-old')
        (self.root / 'current').symlink_to(self.current)
        self.record = self.root / 'backups/home-site-before-test/previous.json'
        self.record.parent.mkdir(parents=True)
        self.write_record(self.rollback)
        self.containers = []
        self.images = [
            (CURRENT_IMAGE, 'bird-atlas-station:local'),
            (ROLLBACK_IMAGE, 'bird-atlas-station:rollback'),
            (OLD_IMAGE, 'bird-atlas-station:old'),
            (OLD_IMAGE, 'another-project:keep'),
        ]
        self.queries = []

    def release(self, name):
        directory = self.root / name
        station = directory / 'bird-atlas-station'
        station.mkdir(parents=True)
        (station / 'compose.yaml').write_text('services: {}\n')
        old = time.time() - 72 * 3600
        os.utime(directory, (old, old))
        return station

    def write_record(self, rollback):
        self.record.write_text(json.dumps({'link': str(rollback.relative_to(self.root)),
                                           'image': ROLLBACK_IMAGE}))

    def docker(self, *args):
        self.queries.append(args)
        if args == ('docker', 'ps', '-q'):
            return '\n'.join('container-' + str(index) for index in range(len(self.containers)))
        if args[:2] == ('docker', 'inspect'):
            return json.dumps(self.containers)
        if args[:3] == ('docker', 'image', 'inspect'):
            return CURRENT_IMAGE if args[3] == 'bird-atlas-station:local' else ROLLBACK_IMAGE
        if args[:3] == ('docker', 'image', 'ls'):
            return '\n'.join(image + ' ' + tag for image, tag in self.images)
        raise AssertionError('Unexpected Docker command: ' + repr(args))

    def run_cleanup(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(retention, 'command', side_effect=self.docker), \
                patch.object(retention.subprocess, 'run') as writes, \
                redirect_stdout(output), redirect_stderr(errors):
            code = retention.main(list(args), root=self.root)
        return code, output.getvalue(), errors.getvalue(), writes

    @contextmanager
    def other_process_holds_lock(self, *, replace_rollback=None):
        script = '''import fcntl,json,sys,time
from pathlib import Path
with Path(sys.argv[1]).open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 print('locked',flush=True)
 if len(sys.argv)>2:
  time.sleep(.2)
  Path(sys.argv[2]).write_text(sys.argv[3])
 else:
  sys.stdin.readline()
'''
        args = [sys.executable, '-B', '-c', script, str(self.root / '.home-release.lock')]
        if replace_rollback is not None:
            args.extend([str(self.record), json.dumps({'link': str(replace_rollback.relative_to(self.root)),
                                                       'image': ROLLBACK_IMAGE})])
        child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'locked')
            yield child
        finally:
            if child.poll() is None and replace_rollback is None:
                child.stdin.write('\n'); child.stdin.flush()
            try:
                _, error = child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill(); child.communicate(); raise
            self.assertEqual(child.returncode, 0, error)

    def test_wait_reads_new_rollback_only_after_real_child_releases_lock(self):
        latest = self.release('release-next-rollback')
        with self.other_process_holds_lock(replace_rollback=latest):
            start = time.monotonic()
            code, output, errors, writes = self.run_cleanup('--apply', '--grace-hours', '0', '--wait-lock', '2')
        self.assertEqual(code, 0, errors)
        self.assertGreaterEqual(time.monotonic() - start, .15)
        self.assertTrue(self.current.is_dir())
        self.assertTrue(latest.is_dir())
        self.assertFalse(self.rollback.parent.exists(), 'the pre-wait rollback must not be reused')
        self.assertFalse(self.obsolete.parent.exists())
        self.assertIn(str(latest), output)
        self.assertIn((['docker', 'builder', 'prune', '--force'],), [call.args for call in writes.call_args_list])

    def test_busy_and_timeout_defer_without_reading_metadata_or_docker(self):
        self.record.write_text('invalid JSON must not be read while busy')
        for wait in ('0', '.05'):
            with self.subTest(wait=wait), self.other_process_holds_lock(), \
                    patch.object(retention, 'create_plan') as plan, \
                    patch.object(retention.shutil, 'rmtree') as delete:
                code, output, errors, writes = self.run_cleanup('--apply', '--wait-lock', wait)
                self.assertEqual(code, 0, errors)
                self.assertIn('Cleanup deferred', output)
                plan.assert_not_called(); delete.assert_not_called(); writes.assert_not_called()
                self.assertEqual(self.queries, [])
        self.assertTrue(self.obsolete.is_dir())

    def test_apply_preserves_current_rollback_mounts_workdirs_grace_and_data(self):
        mounted = self.release('release-mounted')
        workdir = self.release('release-workdir')
        recent = self.release('release-recent')
        os.utime(recent.parent, None)
        booper = self.release('booper.old')
        legacy = self.release('release.legacy')
        link = self.root / 'release-symlink'
        link.symlink_to(self.obsolete.parent, target_is_directory=True)
        data = self.root / 'recordings'
        data.mkdir(); (data / 'bird.wav').write_bytes(b'original clip')
        database = self.root / 'observations.db'; database.write_bytes(b'observations')
        self.containers = [{'Image': RUNNING_IMAGE,
            'Config': {'Labels': {'com.docker.compose.project.working_dir': str(workdir)}},
            'Mounts': [{'Type': 'bind', 'Source': str(mounted / 'site')},
                       {'Type': 'volume', 'Source': str(data)}]}]
        self.images.extend([(RUNNING_IMAGE, 'bird-atlas-station:running'),
                            (CURRENT_IMAGE, 'bird-atlas-station:old-alias')])
        code, _, errors, writes = self.run_cleanup('--apply')
        self.assertEqual(code, 0, errors)
        for path in (self.current, self.rollback, mounted, workdir, recent):
            self.assertTrue(path.is_dir(), path)
        self.assertFalse(self.obsolete.parent.exists())
        self.assertFalse(booper.parent.exists()); self.assertFalse(legacy.parent.exists())
        self.assertTrue(link.is_symlink())
        self.assertEqual((data / 'bird.wav').read_bytes(), b'original clip')
        self.assertEqual(database.read_bytes(), b'observations')
        self.assertTrue(self.record.is_file())
        self.assertEqual([call.args[0] for call in writes.call_args_list], [
            ['docker', 'image', 'rm', 'bird-atlas-station:old'],
            ['docker', 'builder', 'prune', '--force']])

    def test_mount_of_deployment_parent_protects_its_contents(self):
        self.containers = [{'Image': RUNNING_IMAGE, 'Config': {'Labels': None},
                            'Mounts': [{'Type': 'bind', 'Source': str(self.root)}]}]
        code, _, errors, _ = self.run_cleanup('--apply', '--grace-hours', '0')
        self.assertEqual(code, 0, errors)
        self.assertTrue(self.obsolete.is_dir())

    def test_dry_run_makes_no_destructive_calls(self):
        code, output, errors, writes = self.run_cleanup('--grace-hours', '0')
        self.assertEqual(code, 0, errors)
        self.assertIn('Would remove old deployment', output)
        self.assertTrue(self.obsolete.is_dir()); writes.assert_not_called()

    def test_invalid_protection_or_image_list_fails_before_any_delete(self):
        changes = ('missing metadata', 'invalid metadata', 'outside rollback', 'invalid containers', 'invalid images')
        for change in changes:
            with self.subTest(change=change):
                self.write_record(self.rollback); self.containers = []
                self.images = [(OLD_IMAGE, 'bird-atlas-station:old')]
                if change == 'missing metadata': self.record.unlink()
                elif change == 'invalid metadata': self.record.write_text('[]')
                elif change == 'outside rollback': self.record.write_text(json.dumps({'link':'/tmp','image':ROLLBACK_IMAGE}))
                elif change == 'invalid containers': self.containers = [{'Image':'not-an-image'}]
                elif change == 'invalid images': self.images = [('not-an-image','bird-atlas-station:old')]
                with patch.object(retention.shutil, 'rmtree') as delete:
                    code, _, errors, writes = self.run_cleanup('--apply', '--grace-hours', '0')
                self.assertEqual(code, 1)
                self.assertIn('Cleanup stopped', errors)
                delete.assert_not_called(); writes.assert_not_called()
                self.assertTrue(self.obsolete.is_dir())

    def test_docker_failure_fails_closed(self):
        with patch.object(retention, 'command', side_effect=subprocess.CalledProcessError(1, ['docker'])), \
                patch.object(retention.subprocess, 'run') as writes, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(retention.main(['--apply'], root=self.root), 1)
        self.assertTrue(self.obsolete.is_dir()); writes.assert_not_called()

    def test_invalid_numeric_arguments_do_not_create_a_lock(self):
        for option, value in (('--wait-lock','nan'), ('--wait-lock','inf'), ('--wait-lock','-1'),
                              ('--wait-lock','301'), ('--grace-hours','-1'), ('--grace-hours','nan')):
            with self.subTest(option=option, value=value), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    retention.main([option, value], root=self.root)
                self.assertEqual(error.exception.code, 2)
        self.assertFalse((self.root / '.home-release.lock').exists())

    def test_import_does_not_parse_arguments_or_touch_the_station(self):
        code = ('import sys;sys.path.insert(0,sys.argv[1]);sys.argv=["cleanup","--not-a-real-option"];'
                'import release_retention;print("imported")')
        result = subprocess.run([sys.executable, '-B', '-c', code, str(Path(retention.__file__).parent)],
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'imported')


if __name__ == '__main__':
    unittest.main()
