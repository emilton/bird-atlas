#!/usr/bin/env bash
# Install alongside a host-network Home Assistant on a fresh Debian/Ubuntu broker host.
set -euo pipefail
umask 077
if [[ $# != 2 || $EUID == 0 ]]; then
    echo "Run as your normal user: bash install.sh SERVER_LAN_IPV4 birdatlas_STATION_ID" >&2
    exit 2
fi
addr=$1
node=$2
[[ $node =~ ^birdatlas_[0-9a-f]{12}$ ]] || { echo "Invalid station ID" >&2; exit 2; }
python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$addr"
dev=$(ip -o -4 addr show | awk -v a="$addr" 'split($4,b,"/") && b[1]==a {print $2; exit}')
[[ -n $dev ]] || { echo "Choose an IPv4 address assigned to this host" >&2; exit 2; }
secrets="${XDG_CONFIG_HOME:-$HOME/.config}/bird-atlas-broker"
conf=/etc/mosquitto/conf.d/bird-atlas.conf
tls=/etc/mosquitto/certs/bird-atlas
sudo -v
install -d -m 700 "$secrets"
exec 9>"$secrets/install.lock"
flock -x 9
if [[ ! -f $conf && ! -f $secrets/identity ]] && { systemctl is-active --quiet mosquitto || ss -H -ltn '( sport = :1883 or sport = :8883 )' | grep -q .; }; then
    echo "An existing MQTT broker is present. Configure the Pi to use it." >&2; exit 1
fi
# Store the installation identity first, so a failed package installation is retryable.
identity="$addr $node"
if [[ -f $secrets/identity && $(cat "$secrets/identity") != "$identity" ]]; then
    echo "This installation already belongs to another address or station." >&2; exit 1
fi
echo "$identity" > "$secrets/identity"
if ! command -v mosquitto_passwd >/dev/null || ! command -v mosquitto_sub >/dev/null; then
    sudo apt-get install -y mosquitto mosquitto-clients
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for account in birdatlas homeassistant; do
    if [[ ! -s $secrets/$account.password ]]; then
        openssl rand -hex 32 > "$work/new-password"
        install -m 600 "$work/new-password" "$secrets/$account.password"
    fi
    printf '%s:%s\n' "$account" "$(cat "$secrets/$account.password")" >> "$work/passwd"
done
mosquitto_passwd -U "$work/passwd"
if ! sudo test -s "$tls/server.key" || ! sudo test -s "$tls/server.crt"; then
    openssl req -x509 -newkey rsa:3072 -nodes -days 730 -subj "/CN=$addr" \
        -addext "subjectAltName=IP:$addr" -addext 'extendedKeyUsage=serverAuth' \
        -keyout "$work/server.key" -out "$work/server.crt" 2>/dev/null
    sudo install -d -m 750 -o root -g mosquitto "$tls"
    sudo install -m 640 -o root -g mosquitto "$work/server.key" "$tls/server.key"
    sudo install -m 644 "$work/server.crt" "$tls/server.crt"
fi
sudo cat "$tls/server.crt" > "$secrets/server.crt"
cat > "$work/acl" <<EOF
user birdatlas
topic write birdatlas/${node#birdatlas_}/#
topic write homeassistant/binary_sensor/$node/+/config
topic write homeassistant/sensor/$node/+/config
topic read homeassistant/status

user homeassistant
topic read homeassistant/#
topic read birdatlas/${node#birdatlas_}/#
topic write homeassistant/status
EOF
cat > "$work/bird-atlas.conf" <<EOF
allow_anonymous false
password_file $tls/passwd
acl_file $tls/acl
listener 1883 127.0.0.1
listener 8883 $addr
certfile $tls/server.crt
keyfile $tls/server.key
tls_version tlsv1.2
EOF
sudo install -m 640 -o root -g mosquitto "$work/passwd" "$work/acl" "$tls/"
sudo install -m 644 "$work/bird-atlas.conf" "$conf"
sudo systemctl enable mosquitto
sudo systemctl restart mosquitto
sudo systemctl is-active --quiet mosquitto
if command -v ufw >/dev/null && sudo ufw status | grep -q '^Status: active'; then
    subnet=$(ip -4 route show dev "$dev" proto kernel scope link | awk -v a="$addr" 'index($0,"src "a" ") || $NF==a {print $1; exit}')
    [[ -n $subnet ]] || { echo "Could not identify the connected LAN subnet" >&2; exit 1; }
    sudo ufw allow in on "$dev" from "$subnet" to "$addr" port 8883 proto tcp
fi
echo "Broker ready. Home Assistant uses 127.0.0.1:1883; the station uses mqtts://$addr:8883."
