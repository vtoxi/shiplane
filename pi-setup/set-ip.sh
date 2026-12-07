#!/usr/bin/env bash
# Give the Pi a fixed IP (default 192.168.1.100/24, gateway 192.168.1.1) with automatic rollback.
# Run detached (SSH drops when the address changes):
#   sudo nohup setsid bash set-ip.sh 192.168.1.100 192.168.1.1 > ~/set-ip.log 2>&1 &
set -uo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
NEW="${1:-192.168.1.100}"; GW="${2:-192.168.1.1}"
CON="$(nmcli -t -f NAME,DEVICE con show --active | awk -F: '$2!="lo"&&$2!=""{print $1; exit}')"
echo "connection: $CON -> $NEW via $GW"

nmcli con mod "$CON" ipv4.method manual ipv4.addresses "$NEW/24" ipv4.gateway "$GW" ipv4.dns "$GW 9.9.9.9"

# keep Pi-hole's saved address and the local names in step with the new IP
sed -i "s|^IPV4_ADDRESS=.*|IPV4_ADDRESS=$NEW/24|" /etc/pihole/setupVars.conf 2>/dev/null || true
pihole-FTL --config dns.hosts "[\"$NEW openhab.home.arpa\", \"$NEW pihole.home.arpa\"]" >/dev/null

nmcli con up "$CON"
sleep 20
if ping -c3 -W2 "$GW" >/dev/null 2>&1 && ip -4 addr show | grep -q "inet $NEW/"; then
  echo "OK: $NEW is up and the gateway answers"
else
  echo "FAILED: rolling back to DHCP"
  nmcli con mod "$CON" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns ""
  nmcli con up "$CON"
fi
systemctl restart pihole-FTL
