#!/usr/bin/env bash
# Public HTTPS for openHAB with a Let's Encrypt certificate, issued by Caddy itself (HTTP-01, no DNS token needed).
#   https://openhab.home.shiplane.uk  -> openHAB (the only thing reachable from the internet)
# Needs, before running:
#   1. DNS (Cloudflare, "DNS only"/grey cloud):  openhab.home.shiplane.uk  A  <your static public IP>
#   2. Router forwards TCP 80 and 443 to this Pi (Let's Encrypt validates over port 80).
# Run on the Pi:  sudo bash letsencrypt.sh openhab.home.shiplane.uk --accept-tos
# Pi-hole's admin and the IP / .home.arpa addresses stay reachable ONLY from the home LAN and the VPN.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
NAME="${1:?usage: letsencrypt.sh <public-hostname> --accept-tos}"
[ "${2:-}" = "--accept-tos" ] || { echo "Add --accept-tos to confirm you accept the Let's Encrypt Subscriber Agreement (https://letsencrypt.org/repository/)"; exit 1; }
IP="$(hostname -I | awk '{print $1}')"

# LAN clients resolve the public name to the Pi directly (no round trip through the router)
pihole-FTL --config dns.hosts "[\"$IP openhab.home.arpa\", \"$IP pihole.home.arpa\", \"$IP $NAME\"]" >/dev/null
systemctl restart pihole-FTL

cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak.$(date +%s)"
cat > /etc/caddy/Caddyfile <<EOF
# public: openHAB only, trusted Let's Encrypt certificate (Caddy gets and renews it automatically)
$NAME {
	reverse_proxy 127.0.0.1:8080
	header {
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		Referrer-Policy no-referrer
		-Server
	}
}

# private: only the home LAN and the WireGuard VPN (local certificate, as before)
openhab.home.arpa, https://$IP {
	tls internal
	@outside not remote_ip private_ranges
	respond @outside 403
	reverse_proxy 127.0.0.1:8080
}
pihole.home.arpa, https://$IP:8444 {
	tls internal
	@outside not remote_ip private_ranges
	respond @outside 403
	reverse_proxy 127.0.0.1:8081
}
EOF
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
systemctl reload caddy

echo "== waiting for the certificate (up to 2 min)"
for i in $(seq 1 24); do
  ISS="$(echo | openssl s_client -connect 127.0.0.1:443 -servername "$NAME" 2>/dev/null | openssl x509 -noout -issuer 2>/dev/null || true)"
  case "$ISS" in *"Let's Encrypt"*) break;; esac; sleep 5
done
echo "issuer: ${ISS:-none yet}"
journalctl -u caddy --no-pager -n 8 | cut -c1-200
