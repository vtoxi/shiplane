#!/usr/bin/env python3
"""Install (or upgrade) Coderunner ON the server, so it can be used from anywhere with a login.

    python scripts/install_on_server.py --domain server.example.com --admin-email you@example.com

Run it from your own computer; it uses the SSH settings in server.json. Works on a fresh Debian/Ubuntu VPS from
any provider. What it sets up on the server:
  * python3, curl, Caddy and cloudflared from their official apt repositories, when missing
  * a system user "coderunner" with passwordless sudo (the app manages the server), code in /opt/coderunner
  * /etc/coderunner.env (root only): sign-in mode, secure cookies, allowed hostname, data folder
  * no provider credentials: Cloudflare, DNS providers and Git are connected per install in Settings
  * /var/lib/coderunner: accounts database, activity log, API key hashes
  * a systemd service (listens on 127.0.0.1:8765 only) and a Caddy site for the domain
Running it again upgrades the code and keeps settings, accounts and data.
"""
import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from coderunner import config  # noqa: E402
from coderunner.runner import popen, q  # noqa: E402

INCLUDE = ['app.py', 'README.md', 'coderunner', 'web']
SKIP = {'__pycache__', 'node_modules', '.git'}

INSTALL = r'''set -euo pipefail
APP=/opt/coderunner; DATA=/var/lib/coderunner; ENVF=/etc/coderunner.env
DOMAIN=__DOMAIN__; ADMIN=__ADMIN__
echo "== packages (fresh Debian/Ubuntu VPS from any provider)"
command -v apt-get >/dev/null || { echo "Needs Debian or Ubuntu (apt-get)"; exit 1; }
command -v sudo >/dev/null || { [ "$(id -u)" = 0 ] && apt-get update -qq && apt-get install -y -qq sudo >/dev/null; }
export DEBIAN_FRONTEND=noninteractive
NEED=""
for p in python3 curl gpg; do command -v $p >/dev/null || NEED="$NEED $p"; done
[ -n "$NEED" ] && { sudo apt-get update -qq; sudo apt-get install -y -qq $NEED >/dev/null; }
if ! command -v caddy >/dev/null; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo apt-get update -qq; sudo apt-get install -y -qq caddy >/dev/null
fi
if ! command -v cloudflared >/dev/null; then
  sudo mkdir -p --mode=0755 /usr/share/keyrings
  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
  echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null
  sudo apt-get update -qq; sudo apt-get install -y -qq cloudflared >/dev/null
fi
grep -q '^import sites/\*.caddy' /etc/caddy/Caddyfile || echo 'import sites/*.caddy' | sudo tee -a /etc/caddy/Caddyfile >/dev/null
echo "python3 $(python3 -V 2>&1 | cut -d' ' -f2), $(caddy version | cut -d' ' -f1), cloudflared $(cloudflared --version 2>&1 | awk '{print $3}')"
echo "== user and folders"
id coderunner >/dev/null 2>&1 || sudo useradd -r -m -d $APP -s /usr/sbin/nologin coderunner
sudo mkdir -p $APP $DATA
echo "== code"
sudo find $APP/coderunner $APP/web -mindepth 1 -delete 2>/dev/null || true
sudo tar -xzf /tmp/coderunner.tgz -C $APP
rm -f /tmp/coderunner.tgz
[ -f $APP/server.json ] || printf '{"mode":"local","host":"","user":"","key":"","domains":[]}\n' | sudo tee $APP/server.json >/dev/null
echo "== settings (/etc/coderunner.env, root only)"
if [ ! -f $ENVF ]; then
  sudo tee $ENVF >/dev/null <<ENV
CODERUNNER_AUTH=login
CODERUNNER_ADMIN_EMAIL=$ADMIN
CODERUNNER_SECURE_COOKIES=1
CODERUNNER_BEHIND_PROXY=1
CODERUNNER_ALLOW_HOSTS=$DOMAIN
CODERUNNER_DATA=$DATA
ENV
fi
sudo chmod 600 $ENVF
OLDHOSTS=$(sudo grep '^CODERUNNER_ALLOW_HOSTS=' $ENVF 2>/dev/null | head -1 || true)      # remembered so a failed install can put it back
# >>> sync-hosts: the app only answers on the hostname it was installed for, so a changed --domain must change this too (the old hostname stops working)
if sudo grep -q '^CODERUNNER_ALLOW_HOSTS=' $ENVF; then sudo sed -i "s/^CODERUNNER_ALLOW_HOSTS=.*/CODERUNNER_ALLOW_HOSTS=$DOMAIN/" $ENVF; else echo "CODERUNNER_ALLOW_HOSTS=$DOMAIN" | sudo tee -a $ENVF >/dev/null; fi
# <<< sync-hosts
# providers are connected per install in Settings; an old env token moves into cloudflare.json so the screen can change it
if sudo grep -q '^CLOUDFLARE_API_TOKEN=' $ENVF; then
  sudo python3 - $ENVF $APP/cloudflare.json <<'PY'
import json, os, sys
env, cf = sys.argv[1], sys.argv[2]
tok = [l.split('=', 1)[1].strip() for l in open(env) if l.startswith('CLOUDFLARE_API_TOKEN=')][0]
try:
    c = json.load(open(cf))
except (OSError, ValueError):
    c = {}
if not c.get('api_token'):
    c['api_token'] = tok
    fd = os.open(cf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(c, f, indent=2)
keep = [l for l in open(env).readlines() if not l.startswith('CLOUDFLARE_API_TOKEN=')]   # read fully before truncating
open(env, 'w').writelines(keep)
PY
  echo "cloudflare token moved from $ENVF to the app settings (change it in Settings)"
fi
sudo chown -R coderunner:coderunner $APP $DATA
sudo chmod 700 $DATA
echo "== sudo for the service user (it manages this server)"
echo 'coderunner ALL=(ALL) NOPASSWD:ALL' | sudo tee /etc/sudoers.d/coderunner >/dev/null
sudo chmod 440 /etc/sudoers.d/coderunner
sudo visudo -cf /etc/sudoers.d/coderunner >/dev/null
echo "== service"
sudo tee /etc/systemd/system/coderunner.service >/dev/null <<UNIT
[Unit]
Description=Coderunner (deploy and server manager)
After=network.target

[Service]
User=coderunner
WorkingDirectory=$APP
EnvironmentFile=$ENVF
Environment=PYTHONUNBUFFERED=1
Environment=MALLOC_ARENA_MAX=2
ExecStart=/usr/bin/python3 $APP/app.py --no-browser --port 8765
Restart=always
RestartSec=3
Nice=5
TasksMax=256
CPUWeight=50
IOWeight=50

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable coderunner >/dev/null 2>&1
sudo systemctl restart coderunner
echo "== web address"
sudo mkdir -p /etc/caddy/sites
SITEF=/etc/caddy/sites/coderunner.caddy
# >>> caddy-site
BACKUP=$(mktemp); HAD=no; [ -f $SITEF ] && { sudo cp $SITEF $BACKUP; HAD=yes; }
sudo tee $SITEF >/dev/null <<SITE
__SITEHEAD__ {
	encode gzip
	reverse_proxy 127.0.0.1:8765
}
SITE
if ! CHECK=$(sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile 2>&1); then
  echo "Caddy config invalid. Caddy says:"
  echo "$CHECK" | tail -n 15 | sed 's/^/    /'
  RE="(^|[[:space:],/])$(printf '%s' "$DOMAIN" | sed 's/[.]/\\./g')([[:space:],:{]|$)"   # the whole address: sub.DOMAIN sites are not conflicts
  OTHER=$(sudo grep -lE -- "$RE" /etc/caddy/sites/*.caddy /etc/caddy/Caddyfile 2>/dev/null | grep -v "^$SITEF\$" || true)
  if [ -n "$OTHER" ]; then
    echo "Other Caddy files that also mention $DOMAIN (a site defined twice makes the config invalid; remove or edit the old one):"
    echo "$OTHER" | sed 's/^/    /'
  fi
  if [ "$HAD" = yes ]; then sudo cp $BACKUP $SITEF; echo "the previous $SITEF was put back"; else sudo rm -f $SITEF; fi
  rm -f $BACKUP
  # undo the allowed-hostname change too, or the app would refuse the address it was serving before
  sudo sed -i '/^CODERUNNER_ALLOW_HOSTS=/d' $ENVF
  [ -z "$OLDHOSTS" ] || echo "$OLDHOSTS" | sudo tee -a $ENVF >/dev/null
  sudo systemctl restart coderunner
  echo "the allowed hostname is back to: ${OLDHOSTS:-(not set)}"
  exit 1
fi
rm -f $BACKUP
# <<< caddy-site
sudo systemctl reload caddy
for i in $(seq 1 20); do
  OUT=$(curl -s -m 3 -H "Host: $DOMAIN" http://127.0.0.1:8765/api/auth/me 2>/dev/null || true)
  case "$OUT" in *'"auth"'*) break;; esac
  sleep 1
done
echo "app answers: $OUT"
echo "service: $(systemctl is-active coderunner)"
[ -f $DATA/first-admin-code.txt ] && echo "FIRST_CODE_PENDING=yes" || echo "FIRST_CODE_PENDING=no"
'''


DOMAIN_RE = re.compile(r'^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$')


def render(domain, admin_email, direct_https=False):
    """The install script for one domain. direct_https: Caddy serves https://domain itself (Let's Encrypt; DNS must point at the server and ports 80/443 be open);
    otherwise it serves plain http://domain behind a Cloudflare tunnel or another proxy that provides https."""
    domain = domain.strip().lower()
    if not DOMAIN_RE.match(domain):
        raise ValueError('--domain must be a hostname like shiplane.example.com')
    head = 'http://%s, https://%s' % (domain, domain) if direct_https else 'http://%s' % domain
    return INSTALL.replace('__DOMAIN__', q(domain)).replace('__ADMIN__', q(admin_email.lower())).replace('__SITEHEAD__', head)


def pack():
    fd, path = tempfile.mkstemp(suffix='.tgz')
    os.close(fd)
    with tarfile.open(path, 'w:gz') as t:
        for item in INCLUDE:
            full = os.path.join(ROOT, item)
            if os.path.isdir(full):
                for dirpath, dirs, files in os.walk(full):
                    dirs[:] = [d for d in dirs if d not in SKIP]
                    for f in files:
                        if not f.endswith('.pyc'):
                            p = os.path.join(dirpath, f)
                            t.add(p, arcname=os.path.relpath(p, ROOT).replace(os.sep, '/'))
            else:
                t.add(full, arcname=item)
    return path


PREFLIGHT = r'''DOMAIN=__DOMAIN__
RE="(^|[[:space:],/])$(printf '%s' "$DOMAIN" | sed 's/[.]/\\./g')([[:space:],:{]|$)"   # the whole address: sub.DOMAIN sites are not conflicts
sudo grep -lE -- "$RE" /etc/caddy/sites/*.caddy /etc/caddy/Caddyfile 2>/dev/null | grep -v '/coderunner\.caddy$' | sed 's/^/CONFLICT /' || true
'''


def behind_origin():
    """How many commits origin/main has that this checkout lacks (0 when git or the network is unavailable)."""
    try:
        subprocess.run(['git', 'fetch', '-q'], cwd=ROOT, timeout=20, capture_output=True)
        out = subprocess.run(['git', 'rev-list', '--count', 'HEAD..@{u}'], cwd=ROOT, timeout=10, capture_output=True, text=True).stdout.strip()
        return int(out or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def check_ssh(cfg):
    """Log in once before anything is packed or uploaded, so a refused key or a wrong host shows ssh's own message."""
    p = popen(cfg, 'echo shiplane-ssh-ok', stdin=False)
    out = p.stdout.read().decode('utf-8', 'replace').strip()
    if p.wait() or 'shiplane-ssh-ok' not in out:
        hint = ''
        if 'publickey' in out or 'Permission denied' in out:
            hint = '\nThe server did not accept this login: add the public key to ~/.ssh/authorized_keys of user "%s" (and check that the user may log in over ssh).' % cfg['user']
        elif 'Host key verification failed' in out or 'REMOTE HOST IDENTIFICATION' in out:
            hint = '\nThe host key is not trusted: check DEPLOY_KNOWN_HOSTS / known_hosts holds the key of %s.' % cfg['host']
        sys.exit('stopped: cannot log in to %s@%s over ssh:\n%s%s' % (cfg['user'], cfg['host'], out or '(no output)', hint))


def preflight(cfg, domain, direct_https, resolve=socket.gethostbyname, reach=None):
    """(problems, warnings) found before anything is uploaded. Problems stop the install, warnings only inform."""
    problems, warns = [], []
    n = behind_origin()
    if n:
        warns.append('this checkout is %d commit(s) behind origin; run "git pull" first or the server gets older code' % n)
    p = popen(cfg, 'bash -s')
    p.stdin.write(PREFLIGHT.replace('__DOMAIN__', q(domain)).encode())
    p.stdin.close()
    for line in p.stdout.read().decode('utf-8', 'replace').splitlines():
        if line.startswith('CONFLICT '):
            problems.append('%s already defines %s on the server (the installer needs the address for itself): move that file away or pick another domain' % (line[9:], domain))
    if direct_https:
        try:
            ip, want = resolve(domain), resolve(cfg['host'])
            if ip != want:
                warns.append('%s resolves to %s but the server is %s (Let\'s Encrypt cannot issue a certificate until the A record points at it)' % (domain, ip, want))
        except OSError:
            warns.append('%s does not resolve yet: add an A record pointing at %s' % (domain, cfg['host']))
        reach = reach or (lambda port: socket.create_connection((cfg['host'], port), 5).close())
        for port in (80, 443):
            try:
                reach(port)
            except OSError:
                warns.append('port %d on %s is not reachable from here (open it in the provider firewall)' % (port, cfg['host']))
    return problems, warns


def check_public(domain, tries=6, delay=5, fetch=None):
    """(ok, message): does https://domain answer with the app from outside? A fresh certificate can take a few seconds."""
    # Cloudflare answers 403 to urllib's default "Python-urllib" User-Agent, which looked like an outage: identify ourselves
    fetch = fetch or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Shiplane-installer/1.0'}), timeout=10).read().decode('utf-8', 'replace'))
    err = ''
    for i in range(tries):
        try:
            if '"auth"' in fetch('https://%s/api/auth/me' % domain):
                return True, 'https://%s answers' % domain
            err = 'answered, but not with the app'
        except Exception as e:  # noqa: BLE001 - any failure (DNS, TLS, timeout, HTTP) is just "not yet"
            err = str(getattr(e, 'reason', e))
        if i < tries - 1:
            time.sleep(delay)
    return False, 'https://%s did not answer (%s): check the DNS record / tunnel route and that ports 80 and 443 are open' % (domain, err)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--domain', required=True, help='hostname the app will be served on, e.g. server.example.com')
    ap.add_argument('--admin-email', required=True, help='the first super admin (they set their own password)')
    ap.add_argument('--direct-https', action='store_true', help="serve https://DOMAIN straight from this server (Let's Encrypt certificate); use it when DOMAIN points at the server's IP and not at a Cloudflare tunnel")
    args = ap.parse_args()
    cfg = config.load_server()
    if cfg.get('mode') == 'local':
        sys.exit('Run this from your own computer (server.json must be in "ssh" mode).')
    try:
        script = render(args.domain, args.admin_email, args.direct_https)
    except ValueError as e:
        sys.exit(str(e))

    check_ssh(cfg)
    problems, warns = preflight(cfg, args.domain.strip().lower(), args.direct_https)
    for w in warns:
        print('warning: ' + w)
    if problems:
        sys.exit('\n'.join('stopped: ' + m for m in problems))
    print('Packing the app ...')
    tgz = pack()
    print('Uploading %.2f MB to %s ...' % (os.path.getsize(tgz) / 1e6, cfg['host']))
    p = popen(cfg, 'cat > /tmp/coderunner.tgz')
    try:
        with open(tgz, 'rb') as f:
            shutil.copyfileobj(f, p.stdin)
        p.stdin.close()
    except (BrokenPipeError, OSError):                                  # ssh ended early: its own message says why
        p.wait()
        sys.exit('upload failed: ' + p.stdout.read().decode(errors='replace'))
    if p.wait():
        sys.exit('upload failed: ' + p.stdout.read().decode(errors='replace'))
    os.remove(tgz)
    print('Installing ...')
    p = popen(cfg, 'bash -s')
    p.stdin.write(script.encode())
    p.stdin.close()
    pending = False
    for line in iter(p.stdout.readline, b''):
        text = line.decode('utf-8', 'replace').rstrip()
        pending = pending or text == 'FIRST_CODE_PENDING=yes'
        print('  ' + text)
    if p.wait():
        sys.exit('install failed')
    ok, msg = check_public(args.domain.strip().lower())
    print('\n%s: %s' % ('Done' if ok else 'Installed, but NOT reachable yet', msg))
    print('The app now answers only on %s; Caddy no longer serves any older hostname. If an old hostname used its own Cloudflare tunnel route or DNS record, remove those too.' % args.domain)
    if pending:
        print('Open https://%s and choose "Set up your account". Get your one-time activation code with:\n  ssh %s%s@%s "sudo cat /var/lib/coderunner/first-admin-code.txt"' % (args.domain, '-i %s ' % cfg['key'] if cfg['key'] else '', cfg['user'], cfg['host']))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
