"""Render the Ubuntu gateway configuration into a staging directory."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil

HERE = Path(__file__).resolve().parent


def public_request_budgets(config):
    """Keep gateway regeneration compatible with an older installed template."""
    old = "    limit_req_zone $server_port zone=atlas_saves:1m rate=12r/m;"
    limits = ('    # Empty keys exempt reads; presence has its own browsing budget.\n'
              '    map $request_method $atlas_write_key {\n'
              '        default "";\n'
              '        POST $server_port;\n'
              '    }\n'
              '    limit_req_zone $atlas_write_key zone=atlas_save_posts:1m rate=12r/m;\n'
              '    limit_req_zone $atlas_write_key zone=atlas_presence:1m rate=120r/m;')
    if config.count(old) == 1 and "$atlas_write_key" not in config:
        return config.replace(old, old + "\n" + limits)
    if config.count(limits) != 1 or config.count(old) != 1:
        raise ValueError("Could not locate the online gateway's request budgets.")
    return config


def render(output, owner, hostname, public_host="atlas.example.invalid"):
    if not re.fullmatch(r"[A-Za-z0-9._+@-]+", owner) or not re.fullmatch(r"[A-Za-z0-9.-]+", hostname):
        raise ValueError("Enter the Tailscale login and the dedicated device's DNS name.")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", public_host):
        raise ValueError("Enter the public dashboard hostname without a scheme or path.")
    config = Path.home() / ".config"
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    release = Path.home() / ".local/share/bird-atlas-container/current"
    locations = config / "bird-activity-demo/live-locations.conf"
    for path in (runtime, release, locations):
        if not path.is_absolute() or not re.fullmatch(r"[A-Za-z0-9._/-]+", str(path)):
            raise ValueError(f"Unsupported nginx configuration path: {path}")
    rules = HERE / "live-locations.conf"
    if not rules.exists():
        rules = HERE.parents[1] / "public-bird-atlas/origin/live-locations.conf"
    private = (HERE / "private.nginx.conf.in").read_text()
    public = public_request_budgets((HERE / "public.nginx.conf.in").read_text()).replace("__PUBLIC_HOST__", public_host)
    files = {
        "bird-atlas-link/nginx.conf": private.replace("__TAILNET_HOST__", hostname).replace("__OWNER_LOGIN__", owner),
        "bird-activity-demo/nginx.conf": public.replace("__RUNTIME__", str(runtime / "bird-activity-demo"))
                                               .replace("__LOCATIONS__", str(locations)),
        "bird-activity-demo/live-locations.conf": rules.read_text().replace("__PUBLIC_HOST__", public_host).replace("__STATION_SITE__", str(release / "atlas/site")),
    }
    microphones = Path.home() / ".local/share/bird-atlas-microphones/current"
    if (microphones / "private.conf").is_file():
        name = "bird-atlas-link/nginx.conf"
        anchor = "        location = / { return 302 /birds/; }"
        files[name] = files[name].replace(anchor, f"        include {microphones}/private.conf;\n" + anchor)
    if (microphones / "dashboard-manifest.json").is_file():
        # Re-rendering the base gateways must preserve the paired dashboard.
        if not (microphones / "public.conf").is_file():
            raise ValueError("The paired public dashboard configuration is missing.")
        name = "bird-activity-demo/live-locations.conf"
        manifest = json.loads((microphones / "dashboard-manifest.json").read_text())
        legacy = f"include {release}/gateway/camera-history.conf;"
        paired = f"include {microphones}/public.conf;"
        lines = [line for line in files[name].splitlines() if line.strip() not in (legacy, paired)]
        files[name] = (paired + "\n" if manifest.get("schema") == 2 else "\n".join(lines).rstrip() + "\n\n" + paired + "\n")
        if manifest.get("schema") == 2:
            name = "bird-activity-demo/nginx.conf"
            anchor = '        "POST:/live/settings-save" 1;'
            for route in ("settings", "listen", "stop", "presence"):
                entry = f'        "POST:/live/api/microphones/{route}" 1;'
                if entry not in files[name]:
                    files[name] = files[name].replace(anchor, anchor + "\n" + entry)
            for route in ("subscribe", "unsubscribe", "stars", "test", "status"):
                entry = f'        "POST:/live/api/push/{route}" 1;'
                if entry not in files[name]:
                    files[name] = files[name].replace(anchor, anchor + "\n" + entry)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, content in files.items():
        dest = output / name
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        dest.write_text(content)
    units = output / "systemd/user"
    units.mkdir(parents=True)
    for unit in HERE.glob("*.service"):
        shutil.copyfile(unit, units / unit.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--owner-login", required=True)
    parser.add_argument("--tailnet-host", required=True)
    parser.add_argument("--public-host", default="atlas.example.invalid", help="public dashboard hostname")
    args = parser.parse_args()
    render(args.output, args.owner_login, args.tailnet_host, args.public_host)
