"""Give an active embedded Pi portal temporary priority over the native recorder."""
import argparse
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from portal_presence import Leases, boot_id, default_embedded, state_path

UNIT = 'bird-atlas-portal-priority@.service'
FILES = ('portal_priority.py', 'portal_presence.py', 'station_mode.py')
INSTALL = Path('/opt/bird-atlas-portal-priority')
SYSTEMD = Path('/etc/systemd/system')


def atomic_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as out:
        try:
            json.dump(value, out); out.write('\n'); out.flush()
            os.chmod(out.name, 0o600); os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


class SystemdRecorder:
    def __init__(self, unit):
        self.unit = unit

    def command(self, *args):
        return subprocess.check_output(['systemctl', *args, self.unit], text=True, timeout=4).strip()

    def snapshot(self):
        text = self.command('show', '-p', 'ActiveState', '-p', 'SubState', '-p', 'UnitFileState',
                            '-p', 'InactiveEnterTimestampMonotonic', '-p', 'Result')
        return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)

    def stop(self):
        self.command('--no-block', 'stop')

    def start(self):
        # Only our successful orderly stop reaches here. Clear the start-rate
        # counter so several legitimate portal visits cannot exhaust it; failed
        # or externally stopped services never enter this path.
        self.command('reset-failed')
        self.command('--no-block', 'start')


class Priority:
    def __init__(self, recorder, marker, *, boot=boot_id, clock=time.monotonic):
        self.recorder, self.marker, self.boot, self.clock = recorder, Path(marker), boot, clock
        try:
            self.owned = json.loads(self.marker.read_text())
            if self.owned.get('boot') != boot() or self.owned.get('phase') not in ('stopping', 'paused'):
                self.clear()
        except (OSError, ValueError, AttributeError):
            self.owned = None

    def save(self, value):
        self.owned = value
        atomic_json(self.marker, value)

    def clear(self):
        self.owned = None
        self.marker.unlink(missing_ok=True)

    def tick(self, active):
        # No systemctl or /proc scans at all when idle and not owning a stop.
        if not active and not self.owned:
            return
        if active and self.owned and 'resume_after' in self.owned:
            self.save({k:v for k,v in self.owned.items() if k != 'resume_after'})
        state = self.recorder.snapshot()
        running = state.get('ActiveState') in ('active', 'activating') and state.get('SubState') != 'auto-restart'
        enabled = state.get('UnitFileState') in ('enabled', 'enabled-runtime')
        if active and running:
            if not enabled:
                return  # A manually running disabled unit is operator-managed.
            self.save({'boot': self.boot(), 'phase': 'stopping', 'resume': enabled})
            self.recorder.stop()
            return
        if not self.owned:
            return  # An already stopped/disabled recorder never becomes ours.
        if state.get('ActiveState') == 'deactivating':
            return
        if state.get('ActiveState') != 'inactive' or state.get('Result') != 'success':
            self.clear()  # Preserve an actual recorder failure for its operator.
            return
        stamp = state.get('InactiveEnterTimestampMonotonic')
        if self.owned['phase'] == 'stopping':
            self.save({**self.owned, 'phase': 'paused', 'inactive_at': stamp})
        elif self.owned.get('inactive_at') != stamp:
            self.clear()  # Another start/stop transition superseded our stop.
            return
        if not active:
            if self.owned.get('resume') and enabled:
                if 'resume_after' not in self.owned:
                    self.save({**self.owned, 'resume_after': self.clock() + 1})
                    return
                if self.clock() < self.owned['resume_after']:
                    return
                self.recorder.start()
            self.clear()


def embedded(home):
    try:
        import station_mode
        return station_mode.validate(json.loads((home / '.config/bird-atlas/station-mode.json').read_text()))['embedded']
    except FileNotFoundError:
        try:
            return default_embedded((home / '.local/share/bird-atlas-site/current/site/index.html').read_bytes())
        except OSError:
            return True  # A headless native Pi without a site defaults embedded.
    except (OSError, ValueError):
        return False  # An invalid mode must not hold recognition paused.


def run(user):
    account = pwd.getpwnam(user)
    home = Path(account.pw_dir)
    marker = Path('/run') / ('bird-atlas-portal-priority-' + user) / 'owned.json'
    controller = Priority(SystemdRecorder('bird-atlas-recorder@' + user + '.service'), marker)
    leases = Leases(state_path(account.pw_uid))
    stopped = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopped.set())
    while not stopped.is_set():
        try:
            controller.tick(embedded(home) and leases.read()['paused'])
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print('Portal priority: ' + str(error), flush=True)
        stopped.wait(2)
    # A deliberate controller stop relinquishes only its own clean pause.
    release_owned(controller)


def release_owned(controller, *, timeout=100, clock=time.monotonic, wait=time.sleep):
    deadline = clock() + timeout
    while controller.owned and clock() < deadline:
        try:
            controller.tick(False)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print('Portal priority cleanup: ' + str(error), flush=True)
        if controller.owned:
            wait(.2)
    if controller.owned:
        raise RuntimeError('Recorder stop did not finish before the portal controller shutdown deadline.')


def stop_controller(service):
    result = subprocess.run(['systemctl', 'stop', service], check=False, timeout=115)
    if result.returncode:
        state = subprocess.run(['systemctl', 'show', service, '-p', 'LoadState', '--value'], text=True, capture_output=True, timeout=4).stdout.strip()
        if state != 'not-found':
            raise subprocess.CalledProcessError(result.returncode, result.args)


def install(source, backup, user):
    if os.geteuid() != 0:
        raise ValueError('Native portal priority installation requires root.')
    pwd.getpwnam(user)
    source, backup = Path(source).resolve(), Path(backup).resolve()
    backup.mkdir(mode=0o700, parents=True, exist_ok=False)
    service = 'bird-atlas-portal-priority@' + user + '.service'
    previous = {'user': user, 'files': {}, 'enabled': subprocess.run(
        ['systemctl', 'is-enabled', '--quiet', service], check=False, timeout=4).returncode == 0,
        'active': subprocess.run(['systemctl', 'is-active', '--quiet', service], check=False, timeout=4).returncode == 0}
    targets = {INSTALL / name: source / name for name in FILES}
    targets[SYSTEMD / UNIT] = source / UNIT
    for index, (dest, src) in enumerate(targets.items()):
        if not src.is_file():
            raise ValueError('Missing portal priority payload: ' + src.name)
        saved = str(index) if dest.is_file() else None
        if saved:
            shutil.copy2(dest, backup / saved)
        previous['files'][str(dest)] = saved
    atomic_json(backup / 'previous.json', previous)
    try:
        stop_controller(service)
        for dest, src in targets.items():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest); dest.chmod(0o644)
        subprocess.run(['systemctl', 'daemon-reload'], check=True, timeout=15)
        subprocess.run(['systemctl', 'enable', '--now', service], check=True, timeout=15)
    except BaseException:
        restore(backup)
        raise


def restore(backup):
    if os.geteuid() != 0:
        raise ValueError('Native portal priority rollback requires root.')
    backup = Path(backup)
    previous = json.loads((backup / 'previous.json').read_text())
    service = 'bird-atlas-portal-priority@' + previous['user'] + '.service'
    stop_controller(service)
    subprocess.run(['systemctl', 'disable', service], check=False, timeout=15)
    for name, saved in previous['files'].items():
        dest = Path(name)
        if saved is None:
            dest.unlink(missing_ok=True)
        else:
            shutil.copy2(backup / saved, dest)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, timeout=15)
    if previous['enabled']:
        subprocess.run(['systemctl', 'enable', service], check=True, timeout=15)
    if previous['active']:
        subprocess.run(['systemctl', 'start', service], check=True, timeout=15)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    p = sub.add_parser('run'); p.add_argument('--user', required=True)
    p = sub.add_parser('install'); p.add_argument('--user', required=True); p.add_argument('--source', type=Path, required=True); p.add_argument('--backup', type=Path, required=True)
    p = sub.add_parser('restore'); p.add_argument('--backup', type=Path, required=True)
    args = parser.parse_args()
    if args.action == 'run': run(args.user)
    elif args.action == 'install': install(args.source, args.backup, args.user)
    else: restore(args.backup)
