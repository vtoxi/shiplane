#!/usr/bin/env bash
# Pi 5 (2 GB) setup: openHAB + Pi-hole + Mosquitto. Free software only.
# Run on the Pi as a normal sudo user:  sudo bash setup.sh
# Safe to re-run. Set the Pi-hole web password afterwards:  sudo pihole setpassword
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
USER_NAME="${SUDO_USER:-pi}"

echo "== 1/6 system update + basics"
apt-get update -y
apt-get upgrade -y
apt-get install -y curl gnupg ca-certificates apt-transport-https unattended-upgrades

echo "== 2/6 Pi-hole (unattended)"
if ! command -v pihole >/dev/null; then
  IF="$(ip route show default | awk '{print $5; exit}')"
  IP="$(ip -4 -o addr show "$IF" | awk '{print $4; exit}')"
  mkdir -p /etc/pihole
  cat > /etc/pihole/setupVars.conf <<EOF
PIHOLE_INTERFACE=$IF
IPV4_ADDRESS=$IP
PIHOLE_DNS_1=9.9.9.9
PIHOLE_DNS_2=1.1.1.1
QUERY_LOGGING=true
INSTALL_WEB_SERVER=true
INSTALL_WEB_INTERFACE=true
BLOCKING_ENABLED=true
DNSMASQ_LISTENING=local
EOF
  curl -sSL https://install.pi-hole.net | bash /dev/stdin --unattended
fi

echo "== 3/6 Java + openHAB"
apt-get install -y default-jre-headless
curl -fsSL https://openhab.jfrog.io/artifactory/api/gpg/key/public | gpg --dearmor --yes -o /usr/share/keyrings/openhab.gpg
echo 'deb [signed-by=/usr/share/keyrings/openhab.gpg] https://openhab.jfrog.io/artifactory/openhab-linuxpkg stable main' > /etc/apt/sources.list.d/openhab.list
apt-get update -y
apt-get install -y openhab openhab-addons
# cap Java heap so the 2 GB Pi never runs out of memory
if grep -q '^EXTRA_JAVA_OPTS' /etc/default/openhab; then
  sed -i 's|^EXTRA_JAVA_OPTS.*|EXTRA_JAVA_OPTS="-Xms192m -Xmx512m"|' /etc/default/openhab
else
  echo 'EXTRA_JAVA_OPTS="-Xms192m -Xmx512m"' >> /etc/default/openhab
fi
systemctl daemon-reload
# start once only: restarting during the first start (slow on a Pi) corrupts karaf's state
systemctl enable --now openhab

echo "== 4/6 Mosquitto (MQTT, localhost only)"
apt-get install -y mosquitto mosquitto-clients
cat > /etc/mosquitto/conf.d/local.conf <<'EOF'
listener 1883 127.0.0.1
allow_anonymous true
EOF
systemctl enable --now mosquitto
systemctl restart mosquitto

echo "== 5/6 weekly openHAB backup (keeps 4)"
mkdir -p "/home/$USER_NAME/backups"
cat > /etc/cron.weekly/openhab-backup <<EOF
#!/bin/sh
openhab-cli backup --full "/home/$USER_NAME/backups/openhab-\$(date +%F).zip"
ls -1t /home/$USER_NAME/backups/openhab-*.zip | tail -n +5 | xargs -r rm --
EOF
chmod +x /etc/cron.weekly/openhab-backup

echo "== 6/6 status"
sleep 5
free -h
for s in pihole-FTL openhab mosquitto; do printf '%-12s %s\n' "$s" "$(systemctl is-active $s)"; done
IP4="$(hostname -I | awk '{print $1}')"
echo
echo "openHAB (first start takes a few minutes): http://$IP4:8080"
echo "Pi-hole admin:                              http://$IP4/admin"
echo "Next: sudo pihole setpassword, give the Pi a router DHCP reservation,"
echo "then set the router's DNS to $IP4 (keep a fallback DNS)."
