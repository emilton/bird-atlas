#!/usr/bin/env python3
"""Keep the current and rollback home releases without racing a deployment."""
import argparse
from dataclasses import dataclass
import fcntl
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


class RetentionError(ValueError):
    pass


@dataclass(frozen=True)
class Plan:
    current: Path
    rollback: Path
    deployments: tuple
    image_tags: tuple


def command(*values):
    return subprocess.check_output(values, text=True).strip()


def image_id(name):
    value = command('docker', 'image', 'inspect', name, '--format', '{{.Id}}')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', value):
        raise RetentionError('Docker did not identify a protected image. Cleanup stopped.')
    return value


def acquire_lock(lock, wait_seconds):
    """Use one deadline; a concurrent health check may briefly own this lock."""
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(.1, remaining))


def create_plan(root, grace_hours, *, now=None):
    """Read fresh state only while the caller owns the deployment lock."""
    root = root.resolve(strict=True)
    current = (root / 'current').resolve(strict=True)
    records = sorted((root / 'backups').glob('home-site-before-*/previous.json'),
                     key=lambda path: path.stat().st_mtime_ns, reverse=True)
    if not records:
        raise RetentionError('Missing rollback metadata. Cleanup stopped.')
    previous = json.loads(records[0].read_text())
    if (not isinstance(previous, dict) or not isinstance(previous.get('link'), str)
            or not previous['link'] or not isinstance(previous.get('image'), str)
            or not previous['image'] or previous['image'].startswith('-')
            or any(character.isspace() for character in previous['image'])):
        raise RetentionError('Invalid rollback metadata. Cleanup stopped.')
    rollback = (root / previous['link']).resolve(strict=True)
    for release in (current, rollback):
        if release.parent.parent != root or not (release / 'compose.yaml').is_file():
            raise RetentionError('Invalid release path. Cleanup stopped.')

    running = command('docker', 'ps', '-q').splitlines()
    containers = json.loads(command('docker', 'inspect', *running)) if running else []
    if not isinstance(containers, list):
        raise RetentionError('Invalid running-container information. Cleanup stopped.')
    keep_images = {image_id('bird-atlas-station:local'), image_id(previous['image'])}
    protected = [current.parent, rollback.parent]
    for container in containers:
        if (not isinstance(container, dict) or not isinstance(container.get('Image'), str)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', container['Image'])
                or not isinstance(container.get('Config'), dict)
                or not isinstance(container.get('Mounts'), list)):
            raise RetentionError('Invalid running-container information. Cleanup stopped.')
        keep_images.add(container['Image'])
        labels = container['Config'].get('Labels') or {}
        if not isinstance(labels, dict):
            raise RetentionError('Invalid container labels. Cleanup stopped.')
        directory = labels.get('com.docker.compose.project.working_dir')
        if directory:
            if not isinstance(directory, str) or not Path(directory).is_absolute():
                raise RetentionError('Invalid container working directory. Cleanup stopped.')
            protected.append(Path(directory).resolve())
        for mount in container['Mounts']:
            if not isinstance(mount, dict):
                raise RetentionError('Invalid container mount. Cleanup stopped.')
            if mount.get('Type') == 'bind':
                source = mount.get('Source')
                if not isinstance(source, str) or not Path(source).is_absolute():
                    raise RetentionError('Invalid container mount. Cleanup stopped.')
                protected.append(Path(source).resolve())

    candidates = set(root.glob('release.*')) | set(root.glob('release-*')) | set(root.glob('booper.*'))
    deployments = []
    now = time.time() if now is None else now
    for path in sorted(candidates):
        if path.is_symlink() or not path.is_dir():
            continue
        # A running bind may be inside a release or contain the whole release.
        if any(item == path or path in item.parents or item in path.parents for item in protected):
            continue
        if now - path.stat().st_mtime < grace_hours * 3600:
            continue
        deployments.append(path)

    image_tags = set()
    lines = command('docker', 'image', 'ls', '-a', '--no-trunc', '--format',
                    '{{.ID}} {{.Repository}}:{{.Tag}}').splitlines()
    for line in lines:
        fields = line.split(' ', 1)
        if (len(fields) != 2 or not re.fullmatch(r'sha256:[0-9a-f]{64}', fields[0])
                or not fields[1] or any(character.isspace() for character in fields[1])):
            raise RetentionError('Invalid Docker image list. Cleanup stopped.')
        ident, tag = fields
        if ident not in keep_images and tag.startswith('bird-atlas-station:'):
            image_tags.add(tag)
    # Complete every protection/format check before the first destructive call.
    return Plan(current, rollback, tuple(deployments), tuple(sorted(image_tags)))


def execute_plan(plan, *, apply=False):
    action = 'Remove' if apply else 'Would remove'
    for path in plan.deployments:
        print(action, 'old deployment', path, flush=True)
        if apply:
            shutil.rmtree(path)
    for tag in plan.image_tags:
        print(action, 'old image tag', tag, flush=True)
        if apply:
            subprocess.run(['docker', 'image', 'rm', tag], check=True)
    if apply:
        subprocess.run(['docker', 'builder', 'prune', '--force'], check=True)
    print('Kept current', plan.current, 'and rollback', plan.rollback, flush=True)


def nonnegative_finite(text):
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError('Enter a finite nonnegative number.') from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError('Enter a finite nonnegative number.')
    return value


def lock_wait(text):
    value = nonnegative_finite(text)
    if value > 300:
        raise argparse.ArgumentTypeError('Wait for the lock for at most 300 seconds.')
    return value


def main(argv=None, *, root=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='remove eligible releases/images and unused build cache')
    parser.add_argument('--grace-hours', type=nonnegative_finite, default=24,
                        help='retain recent deployment directories for this many hours (default: 24)')
    parser.add_argument('--wait-lock', type=lock_wait, default=0,
                        help='wait up to this many seconds for a deployment/check/cleanup (default: 0)')
    args = parser.parse_args(argv)
    root = Path.home() / '.local/share/bird-atlas-container' if root is None else Path(root)
    try:
        with (root / '.home-release.lock').open('a') as lock:
            if not acquire_lock(lock, args.wait_lock):
                print('Cleanup deferred: another deployment, check, or cleanup holds .home-release.lock '
                      f'(waited up to {args.wait_lock:g} seconds).', flush=True)
                return 0
            plan = create_plan(root, args.grace_hours)
            execute_plan(plan, apply=args.apply)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print('Cleanup stopped: ' + str(error), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
