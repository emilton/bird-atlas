"""Install the site alongside an existing Pi detector settings service, as its user."""
import fcntl
import json
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

BASE = Path.home() / ".local/share/bird-atlas-site"
SERVICE = "bird-atlas-settings.service"
DROP = Path.home() / ".config/systemd/user" / (SERVICE + ".d") / "80-offline-atlas.conf"
CONFIG = "[Service]\nExecStart=\nExecStart=/usr/bin/python3 %h/.local/share/bird-atlas-site/current/server.py\n"


def native_priority(release, backup):
    """Transactionally install root control only on a Pi with its recorder unit."""
    board = Path('/proc/device-tree/model')
    if not board.is_file() or b'Raspberry Pi' not in board.read_bytes():
        return None
    import pwd
    user = pwd.getpwuid(os.getuid()).pw_name
    unit = 'bird-atlas-recorder@' + user + '.service'
    state = subprocess.check_output(['systemctl', 'show', unit, '-p', 'LoadState', '--value'], text=True, timeout=4)
    if state.strip() != 'loaded':
        return None
    if backup is None:
        backup = Path(tempfile.mkdtemp(prefix='portal-priority-before-', dir=BASE / 'backups'))
    native = backup / 'native-portal-priority'
    subprocess.run(['sudo', '-n', '/usr/bin/python3', str(release / 'portal_priority.py'), 'install',
                    '--user', user, '--source', str(release), '--backup', str(native)], check=True)
    return native


def restore_native_priority(release, backup):
    if backup is not None:
        subprocess.run(['sudo', '-n', '/usr/bin/python3', str(release / 'portal_priority.py'), 'restore',
                        '--backup', str(backup)], check=True)


def reload_service():
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "restart", SERVICE], check=True)
    board = Path('/proc/device-tree/model')
    if board.is_file() and b'Raspberry Pi' in board.read_bytes():
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
        # WLAN imports the installed site modules at startup too.
        wlan = 'bird-atlas-wlan@' + user + '.service'
        state = subprocess.check_output(['systemctl', 'show', wlan, '-p', 'LoadState', '--value'],
                                        text=True, timeout=4)
        if state.strip() == 'loaded':
            subprocess.run(['sudo', '-n', 'systemctl', 'try-restart', wlan], check=True)


def install(bundle):
    if not (Path.home() / "birdnet-pi-test/detector_settings.py").is_file():
        sys.exit("Install the BirdNET Pi kit and its detector settings service first.")
    state = subprocess.check_output(["systemctl", "--user", "show", SERVICE, "-p", "LoadState", "--value"], text=True)
    if state.strip() != "loaded":
        sys.exit("Enable the Pi kit's bird-atlas-settings.service before installing the atlas.")
    if DROP.exists() and DROP.read_text() != CONFIG:
        sys.exit(f"Existing custom configuration at {DROP}; install stopped.")
    digest = sha256()
    with bundle.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    release = BASE / digest.hexdigest()[:16]
    current = BASE / "current"
    previous = current.readlink() if current.is_symlink() else None
    backup = None
    priority_backup = None
    with tempfile.TemporaryDirectory(dir=BASE) as stage:
        staging = Path(stage)
        if not release.exists():
            with ZipFile(bundle) as package:
                if shutil.disk_usage(BASE).free < sum(i.file_size for i in package.infolist()) + 16 * 2**20:
                    sys.exit("Insufficient free space for the extracted site.")
                for member in package.infolist():
                    path = Path(member.filename)
                    if path == Path("__main__.py"):
                        continue
                    if path.is_absolute() or ".." in path.parts or (str(path) not in {"server.py", "station_activity.py", "activity-species.json", "detector_settings.py", "screen_preview.py", "station_status.py", "retention.py", "detector-birds.json", "station_mode.py", "playback.py", "portal_presence.py", "portal_priority.py", "bird-atlas-portal-priority@.service"} and path.parts[:1] != ("site",)):
                        raise ValueError(f"Unexpected archive entry {path}")
                    dest = staging / "release" / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(member) as src, dest.open("xb") as target:
                        shutil.copyfileobj(src, target)
            (staging / "release").rename(release)
        had_drop = DROP.exists()
        DROP.parent.mkdir(parents=True, exist_ok=True)
        if not had_drop:
            with tempfile.NamedTemporaryFile(dir=DROP.parent, mode="w", delete=False) as cfg:
                cfg.write(CONFIG)
            os.replace(cfg.name, DROP)
        link = staging / "next"
        try:
            if previous is not None and current.resolve() != release:
                # Confirm the retained release is usable before replacing it.
                with urlopen("http://127.0.0.1:8765/api/activity/day", timeout=8) as resp:
                    if json.load(resp).get("state") not in {"ready", "waiting"}:
                        raise RuntimeError("The previous station release did not pass its health check.")
                backup = BASE / "backups" / ("site-before-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
                backup.mkdir(parents=True, mode=0o700)
                shutil.copyfile(DROP, backup / "80-offline-atlas.conf")
                config = Path.home() / ".config/bird-atlas"
                if config.is_dir():
                    shutil.copytree(config, backup / "configuration")
                codec = Path.home() / "birdnet-pi-test/codec-zero/codec_zero.py"
                if codec.is_file():
                    shutil.copyfile(codec, backup / "codec_zero.py")
                (backup / "previous.json").write_text(json.dumps({"previous_release": str(previous),
                    "current_release": str(release), "verified": False}, indent=2) + "\n")
            (BASE / 'backups').mkdir(exist_ok=True)
            if (release / 'portal_priority.py').is_file():
                priority_backup = native_priority(release, backup)
                if backup is not None and priority_backup is not None:
                    metadata = backup / 'previous.json'
                    record = json.loads(metadata.read_text())
                    record['native_portal_priority'] = str(priority_backup)
                    metadata.write_text(json.dumps(record, indent=2) + '\n')
            link.symlink_to(release)
            link.replace(current)
            reload_service()
            for _ in range(25):
                try:
                    with urlopen("http://127.0.0.1:8765/birds/atlas/index.html", timeout=3) as resp:
                        if not resp.headers.get("ETag", "").startswith('"' + release.name + '-'):
                            continue
                    with urlopen("http://127.0.0.1:8765/api/activity/day", timeout=8) as resp:
                        activity = json.load(resp)
                    if activity.get("source") == "station" and activity.get("state") in {"ready", "waiting"}:
                        if backup:
                            metadata = backup / "previous.json"
                            data = json.loads(metadata.read_text())
                            data["verified"] = True
                            metadata.write_text(json.dumps(data, indent=2) + "\n")
                        protected = {release.resolve(), Path(previous).resolve() if previous and Path(previous).is_absolute()
                                     else (BASE / previous).resolve() if previous else release.resolve()}
                        for candidate in BASE.iterdir():
                            if (candidate.is_dir() and not candidate.is_symlink() and candidate.resolve() not in protected
                                    and (candidate / "site").is_dir() and (candidate / "server.py").is_file()):
                                shutil.rmtree(candidate)
                        print(f"Serving release {release.name} at http://127.0.0.1:8765/birds/")
                        return
                except OSError:
                    pass
                time.sleep(.25)
            raise RuntimeError("The station did not serve the new field guide and activity feed.")
        except BaseException:
            try:
                restore_native_priority(release, priority_backup)
            finally:
                if previous is not None:
                    recovery = staging / "previous"
                    recovery.symlink_to(previous)
                    recovery.replace(current)
                elif current.is_symlink() and current.readlink() == release:
                    current.unlink()
                if not had_drop:
                    DROP.unlink()
                reload_service()
            raise


if __name__ == "__main__":
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / ".home-release.lock").open("a") as release_lock, (BASE / ".install.lock").open("a") as lock:
        fcntl.flock(release_lock, fcntl.LOCK_EX)
        fcntl.flock(lock, fcntl.LOCK_EX)
        install(Path(sys.argv[0]).resolve())
