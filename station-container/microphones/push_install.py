"""Install the isolated push sender without changing the station's Docker images."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

UNIT = Path.home() / ".config/systemd/user/bird-atlas-push.service"


def prepare(root, source):
    requirements = (source / "push-requirements.txt").read_bytes()
    runtime = root / ("push-runtime-" + sha256(requirements).hexdigest()[:16])
    if not (runtime / ".complete").exists():
        with tempfile.TemporaryDirectory(prefix="push-setup-", dir=root) as temp:
            stage = Path(temp) / "runtime"
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(stage)], check=True)
            pip = Path(temp) / "pip.pyz"
            with urlopen("https://bootstrap.pypa.io/pip/pip.pyz", timeout=30) as response:
                pip.write_bytes(response.read())
            subprocess.run([str(stage / "bin/python"), str(pip), "install", "--disable-pip-version-check",
                            "--no-cache-dir", "-r", str(source / "push-requirements.txt")], check=True)
            (stage / ".complete").write_bytes(requirements)
            stage.rename(runtime)
    subprocess.run([str(runtime / "bin/python"), "-c", "import pywebpush, cryptography"], check=True)
    return runtime


def snapshot():
    return {"unit": UNIT.read_bytes() if UNIT.exists() else None,
            "enabled": subprocess.run(["systemctl", "--user", "is-enabled", "--quiet", "bird-atlas-push.service"]).returncode == 0,
            "active": subprocess.run(["systemctl", "--user", "is-active", "--quiet", "bird-atlas-push.service"]).returncode == 0}


def apply(root, runtime):
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    UNIT.write_text(f"""[Unit]
Description=Bird Atlas starred bird push notifications
After=network-online.target bird-atlas-link.service

[Service]
ExecStart={runtime}/bin/python -B {root}/current/push.py
Environment=BIRD_ATLAS_PUSH_STATE={root}/state/push
Environment=BIRD_ATLAS_PUBLIC_ORIGIN=__PUBLIC_ORIGIN__
UMask=0077
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "bird-atlas-push.service"], check=True)
    subprocess.run(["systemctl", "--user", "restart", "bird-atlas-push.service"], check=True)


def restore(before):
    subprocess.run(["systemctl", "--user", "stop", "bird-atlas-push.service"], check=True)
    if before["unit"] is None:
        subprocess.run(["systemctl", "--user", "disable", "bird-atlas-push.service"], check=True)
        UNIT.unlink(missing_ok=True)
    else:
        UNIT.write_bytes(before["unit"])
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    if before["unit"] is not None:
        subprocess.run(["systemctl", "--user", "enable" if before["enabled"] else "disable", "bird-atlas-push.service"], check=True)
        if before["active"]:
            subprocess.run(["systemctl", "--user", "start", "bird-atlas-push.service"], check=True)
