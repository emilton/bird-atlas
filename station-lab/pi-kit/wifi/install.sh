#!/bin/sh
set -eu
cd "$(dirname "$0")"
user=$(id -un)
test "$HOME" = "/home/$user"
test -f "$HOME/.local/share/bird-atlas-site/current/server.py"
sha256sum --quiet -c SHA256SUMS
# The matching Pi kit already supplies Pillow, NetworkManager, dnsmasq and Avahi.
for pkg in dbus qrcode; do
    if ! /usr/bin/python3 -c "import $pkg" 2>/dev/null; then
        sudo dpkg -i debs/python3-"$pkg"_*.deb
    fi
done
sudo install -d /opt/bird-atlas-wifi
sudo install -m 644 ./*.py wifi.html wifi.js /opt/bird-atlas-wifi/
sudo install -m 644 ./*.service ./*.socket /etc/systemd/system/
sudo /usr/bin/python3 /opt/bird-atlas-wifi/provision.py
install -d -m 700 "$HOME/.local/share/bird-atlas-setup"
sudo install -m 600 -o "$user" -g "$(id -gn)" /var/lib/bird-atlas-wifi/setup.png "$HOME/.local/share/bird-atlas-setup/setup.png"
country=$(sudo raspi-config nonint get_wifi_country || true)
if [ -z "$country" ] || [ "$country" = "00" ]; then sudo raspi-config nonint do_wifi_country "${1:-US}"; fi
sudo /usr/sbin/rfkill unblock wifi
sudo nmcli radio wifi on
sudo loginctl enable-linger "$user"
drop="$HOME/.config/systemd/user/bird-atlas-settings.service.d"
mkdir -p "$drop"
printf '[Service]\nExecStart=\nExecStart=/usr/bin/python3 /opt/bird-atlas-wifi/portal.py --usb\n' > "$drop/90-phone-setup.conf"
systemctl --user daemon-reload
systemctl --user restart bird-atlas-settings.service
sudo systemctl daemon-reload
sudo systemctl enable --now "bird-atlas-wlan@$user.socket" "bird-atlas-wifi@$user.service"
# The socket stays open while an already running web worker picks up new files.
sudo systemctl try-restart "bird-atlas-wlan@$user.service"
sudo systemctl restart "bird-atlas-wifi@$user.service"
