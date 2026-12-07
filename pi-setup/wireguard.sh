#!/usr/bin/env bash
# WireGuard VPN on the Pi: one UDP port in, access to the whole home LAN (openHAB, Pi-hole, ...).
# Run on the Pi:  sudo bash wireguard.sh <public-ip-or-hostname> [port]     (safe to re-run; keeps existing keys)
# Client configs end up in /home/<user>/wg-clients/ (they contain private keys: keep them private).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
ENDPOINT="${1:?usage: wireguard.sh <public-ip-or-hostname> [port]}"
PORT="${2:-51820}"
USER_NAME="${SUDO_USER:-pi}"
LAN_IF="$(ip route show default | awk '{print $5; exit}')"
LAN_IP="$(ip -4 -o addr show "$LAN_IF" | awk '{print $4; exit}' | cut -d/ -f1)"
NET=10.8.0
CLIENTS=(phone pc)
OUT="/home/$USER_NAME/wg-clients"

apt-get install -y wireguard wireguard-tools qrencode >/dev/null
umask 077
mkdir -p /etc/wireguard "$OUT"
cd /etc/wireguard

[ -f server.key ] || wg genkey | tee server.key | wg pubkey > server.pub
SERVER_PRIV="$(cat server.key)"; SERVER_PUB="$(cat server.pub)"

{
  echo "[Interface]"
  echo "Address = $NET.1/24"
  echo "ListenPort = $PORT"
  echo "PrivateKey = $SERVER_PRIV"
} > wg0.conf

i=2
for c in "${CLIENTS[@]}"; do
  [ -f "client-$c.key" ] || { wg genkey | tee "client-$c.key" | wg pubkey > "client-$c.pub"; wg genpsk > "client-$c.psk"; }
  {
    echo
    echo "[Peer]"
    echo "# $c"
    echo "PublicKey = $(cat client-$c.pub)"
    echo "PresharedKey = $(cat client-$c.psk)"
    echo "AllowedIPs = $NET.$i/32"
  } >> wg0.conf
  cat > "$OUT/$c.conf" <<EOF
[Interface]
PrivateKey = $(cat client-$c.key)
Address = $NET.$i/32
DNS = $LAN_IP

[Peer]
PublicKey = $SERVER_PUB
PresharedKey = $(cat client-$c.psk)
Endpoint = $ENDPOINT:$PORT
# split tunnel: only the VPN and home LAN go through the Pi, everything else goes direct
AllowedIPs = $NET.0/24, 192.168.1.0/24
PersistentKeepalive = 25
EOF
  qrencode -t png -o "$OUT/$c.png" -r "$OUT/$c.conf"
  i=$((i+1))
done
chown -R "$USER_NAME":"$USER_NAME" "$OUT"; chmod 700 "$OUT"; chmod 600 "$OUT"/*

# routing: VPN clients reach LAN devices through the Pi (masquerade), keep the port-5007 rule
echo 'net.ipv4.ip_forward=1' > /etc/sysctl.d/99-wireguard.conf
sysctl -p /etc/sysctl.d/99-wireguard.conf >/dev/null
cat > /etc/nftables.conf <<EOF
#!/usr/sbin/nft -f
flush ruleset
table inet shiplane {
	chain input {
		type filter hook input priority filter; policy accept;
		# openHAB's rules-editor (LSP) service cannot bind to localhost: block it from the network
		tcp dport 5007 iifname != "lo" iifname != "wg0" drop
	}
}
table ip shiplane_nat {
	chain postrouting {
		type nat hook postrouting priority srcnat; policy accept;
		ip saddr $NET.0/24 oifname "$LAN_IF" masquerade
	}
}
EOF
nft -c -f /etc/nftables.conf
systemctl enable --now nftables >/dev/null 2>&1
systemctl restart nftables
systemctl enable wg-quick@wg0 >/dev/null 2>&1
systemctl restart wg-quick@wg0

echo "== status"
wg show wg0 | sed 's/^\(  *preshared key:\).*/\1 [hidden]/' | head -12
ss -lun | grep ":$PORT " || true
echo "Client configs + QR codes: $OUT  (phone.conf/png, pc.conf/png)"
