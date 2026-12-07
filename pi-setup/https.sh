#!/usr/bin/env bash
# HTTPS for openHAB + Pi-hole on the LAN using Caddy's built-in local CA (free, no domain needed).
#   https://openhab.home.arpa   -> openHAB (127.0.0.1:8080)
#   https://pihole.home.arpa    -> Pi-hole (moved to 127.0.0.1:8081)
#   also by IP: https://<pi-ip> (openHAB) and https://<pi-ip>:8444/admin (Pi-hole)
# Run on the Pi:  sudo bash https.sh        (safe to re-run)
# Then install ~/caddy-root.crt once on each device/browser so it trusts the certs.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
USER_NAME="${SUDO_USER:-pi}"
IP="$(hostname -I | awk '{print $1}')"

echo "== 1/4 free ports 80/443: move Pi-hole web UI to 127.0.0.1:8081"
pihole-FTL --config webserver.port "127.0.0.1:8081"
pihole-FTL --config dns.hosts "[\"$IP openhab.home.arpa\", \"$IP pihole.home.arpa\"]"
systemctl restart pihole-FTL

echo "== 2/4 Caddy"
apt-get install -y caddy
cat > /etc/caddy/Caddyfile <<EOF
openhab.home.arpa, https://$IP {
	tls internal
	reverse_proxy 127.0.0.1:8080
}
pihole.home.arpa, https://$IP:8444 {
	tls internal
	reverse_proxy 127.0.0.1:8081
}
EOF
systemctl enable caddy
systemctl restart caddy

echo "== 3/4 export the local root certificate"
for i in $(seq 1 30); do
  [ -f /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt ] && break; sleep 1
done
install -o "$USER_NAME" -m 644 /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt "/home/$USER_NAME/caddy-root.crt"

echo "== 4/4 status"
systemctl is-active caddy pihole-FTL
curl -sk --resolve openhab.home.arpa:443:127.0.0.1 -o /dev/null -w 'openhab https %{http_code}\n' https://openhab.home.arpa/
curl -sk --resolve pihole.home.arpa:443:127.0.0.1  -o /dev/null -w 'pihole  https %{http_code}\n' https://pihole.home.arpa/admin/
echo "Root cert: /home/$USER_NAME/caddy-root.crt  (copy to your PC and trust it once)"
