set -euo pipefail
NAME=__NAME__; REL=__REL__
[ -d /srv/$NAME/releases/$REL ] || { echo "release $REL not found"; exit 1; }
PREV=$(readlink -f /srv/$NAME/current 2>/dev/null || true)
sudo ln -sfn /srv/$NAME/releases/$REL /srv/$NAME/current
if [ -f /etc/systemd/system/$NAME.service ]; then
  # a restart that hangs or leaves the service down must not leave the site stopped: go back to the release that was running
  if ! sudo timeout 100 systemctl restart $NAME || ! systemctl is-active --quiet $NAME; then
    echo "ACTIVATION FAILED: service $(systemctl is-active $NAME || true)"
    if [ -n "$PREV" ] && [ -d "$PREV" ] && [ "$PREV" != "/srv/$NAME/releases/$REL" ]; then
      sudo ln -sfn "$PREV" /srv/$NAME/current
      sudo timeout 100 systemctl restart $NAME || true
      echo "ROLLED BACK to $(basename "$PREV"), service: $(systemctl is-active $NAME || true)"
    else
      sudo timeout 100 systemctl restart $NAME || true
      echo "no previous release to go back to; restarted, service: $(systemctl is-active $NAME || true)"
    fi
    exit 1
  fi
fi
echo "active release is now $REL"
