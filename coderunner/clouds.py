"""Cloud accounts (many per provider): add a token once, test it, list the account's servers to import. Tokens are stored encrypted (vault.py) and never returned.

Providers with a plain bearer-token API are a table row (`PROVIDERS`): where to list servers and how to read one. Cloudflare is only verified here;
DNS/tunnel keep using cloudflare.json until they are moved over. The old single Hetzner token (settings 'hetzner') is imported as an account on first use.
"""
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request

from . import config, settings, vault

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$')
ID_RE = re.compile(r'^c[0-9a-f]{6}$')
TOKEN_RE = re.compile(r'^[A-Za-z0-9._~+/=:-]{16,400}$')
MAX_ACCOUNTS = 50


def _ip(items, **kw):
    return next((i.get('ip_address') for i in items if i.get('type') == 'public'), '')


# provider -> label, help, check/list URL, servers path in the JSON, field reader
PROVIDERS = {
    'hetzner': {'label': 'Hetzner Cloud', 'help': 'Hetzner Console > your project > Security > API tokens > Generate (Read is enough to list servers).',
                'url': os.environ.get('HETZNER_API_BASE', 'https://api.hetzner.cloud/v1') + '/servers?per_page=50', 'key': 'servers',
                'read': lambda s: {'name': s['name'], 'ip': ((s.get('public_net') or {}).get('ipv4') or {}).get('ip', ''), 'status': s.get('status', ''), 'size': (s.get('server_type') or {}).get('name', '')}},
    'digitalocean': {'label': 'DigitalOcean', 'help': 'DigitalOcean > API > Tokens > Generate new token (read scope is enough).',
                     'url': 'https://api.digitalocean.com/v2/droplets?per_page=200', 'key': 'droplets',
                     'read': lambda s: {'name': s['name'], 'ip': _ip((s.get('networks') or {}).get('v4', [])), 'status': s.get('status', ''), 'size': s.get('size_slug', '')}},
    'vultr': {'label': 'Vultr', 'help': 'Vultr > Account > API > Enable API, then copy the key (and allow this host\'s IP).',
              'url': 'https://api.vultr.com/v2/instances?per_page=100', 'key': 'instances',
              'read': lambda s: {'name': s.get('label') or s.get('hostname', ''), 'ip': s.get('main_ip', ''), 'status': s.get('status', ''), 'size': s.get('plan', '')}},
    'linode': {'label': 'Linode (Akamai)', 'help': 'Linode Cloud Manager > Profile > API Tokens > Create a Personal Access Token (Linodes: read).',
               'url': 'https://api.linode.com/v4/linode/instances?page_size=100', 'key': 'data',
               'read': lambda s: {'name': s['label'], 'ip': (s.get('ipv4') or [''])[0], 'status': s.get('status', ''), 'size': s.get('type', '')}},
    'cloudflare': {'label': 'Cloudflare', 'help': 'Cloudflare dashboard > My Profile > API Tokens > Create Token. Add one account per Cloudflare login.',
                   'url': config.CF_API + '/user/tokens/verify', 'key': None, 'read': None},
}


def _file():
    return os.path.join(config.CONF, 'clouds.json')


def _load():
    try:
        with open(_file(), encoding='utf-8') as f:
            return json.load(f).get('clouds', [])
    except (OSError, ValueError, AttributeError):
        return []


def _save(items):
    os.makedirs(config.CONF, exist_ok=True)
    fd = os.open(_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        config._owner_only(fd)
        json.dump({'clouds': items}, f, indent=1)


def _get(url, token):
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token, 'User-Agent': 'coderunner'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError('HTTP %s' % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError(str(getattr(e, 'reason', e)))


def _servers(provider, token):
    """Check the token against the provider and return its servers [{name, ip, status, size}] ([] for DNS-only providers)."""
    p = PROVIDERS[provider]
    data = _get(p['url'], token)
    if provider == 'cloudflare':
        if (data.get('result') or {}).get('status') != 'active':
            raise RuntimeError('token is not active')
        return []
    return [p['read'](s) for s in data.get(p['key'], [])]


def _migrate(items):
    """The old single Hetzner token (Settings > Integrations) becomes the first Hetzner account. The old setting stays, billing still reads it."""
    tok = str(settings.get('hetzner').get('api_token', '') or '').strip()
    if tok and not any(c['provider'] == 'hetzner' for c in items):
        items.append({'id': 'c' + secrets.token_hex(3), 'provider': 'hetzner', 'name': 'Hetzner (imported)', 'created': int(time.time()), 'token': vault.encrypt(tok)})
        _save(items)
    return items


def _public(c):
    return {'id': c['id'], 'provider': c['provider'], 'label': PROVIDERS[c['provider']]['label'], 'name': c['name'], 'created': c['created']}


def providers():
    return [{'id': k, 'label': v['label'], 'help': v['help'], 'servers': bool(v['key'])} for k, v in PROVIDERS.items()]


def list_clouds():
    return [_public(c) for c in _migrate(_load())]


def add(provider, name, token):
    items = _migrate(_load())
    if provider not in PROVIDERS:
        raise ValueError('Unknown provider')
    name = str(name or '').strip()
    if not NAME_RE.match(name):
        raise ValueError('Give the account a name (letters, numbers, spaces, . _ -)')
    if any(c['name'].lower() == name.lower() for c in items):
        raise ValueError('There is already an account with that name')
    if len(items) >= MAX_ACCOUNTS:
        raise ValueError('At most %d accounts' % MAX_ACCOUNTS)
    token = str(token or '').strip()
    if not TOKEN_RE.match(token):
        raise ValueError('That does not look like an API token')
    try:
        found = _servers(provider, token)
    except RuntimeError as e:
        raise ValueError('%s refused the token (%s)' % (PROVIDERS[provider]['label'], e))
    c = {'id': 'c' + secrets.token_hex(3), 'provider': provider, 'name': name, 'created': int(time.time()), 'token': vault.encrypt(token)}
    items.append(c)
    _save(items)
    return dict(_public(c), servers=len(found))


def _find(cid):
    c = next((c for c in _migrate(_load()) if c['id'] == cid), None)
    if not c:
        raise LookupError('no such cloud account')
    return c


def servers(cid):
    """Live servers of one account, for "Import from cloud"."""
    c = _find(cid)
    try:
        return _servers(c['provider'], vault.decrypt(c['token']))
    except RuntimeError as e:
        raise ValueError('%s: %s' % (PROVIDERS[c['provider']]['label'], e))


def delete(cid):
    items = _migrate(_load())
    c = next((c for c in items if c['id'] == cid), None)
    if not c:
        raise LookupError('no such cloud account')
    items.remove(c)
    _save(items)
