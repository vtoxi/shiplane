"""Cloud accounts (many per provider): add a token once, test it, list the account's servers to import. Tokens are stored encrypted (vault.py) and never returned.

Providers with a plain bearer-token API are a table row (`PROVIDERS`): where to list servers and how to read one. Cloudflare is only verified here;
DNS/tunnel keep using cloudflare.json until they are moved over. The old single Hetzner token (settings 'hetzner') is imported as an account on first use.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import config, settings, vault

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$')
ID_RE = re.compile(r'^c[0-9a-f]{6}$')
TOKEN_RE = re.compile(r'^[A-Za-z0-9._~+/=:-]{16,400}$')
SECRET_RE = re.compile(r'^[\x21-\x7e]{8,400}$')          # providers that need several values in one line (user:password, key:secret:region, ...): any printable character
REGION_RE = re.compile(r'^[a-z]{2}(-[a-z]+)+-[0-9]$')
GUID_RE = re.compile(r'^[0-9a-fA-F-]{36}$')
DETAIL_CAP = 30                                        # providers whose list call has no IP (UpCloud) need one more call per server
MAX_ACCOUNTS = 50


# ---------------------------------------------------------------- providers with their own login or signing (standard library only)
def _call(method, url, headers=None, data=None):
    req = urllib.request.Request(url, data=data, method=method, headers=dict({'User-Agent': 'coderunner'}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError('HTTP %s' % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(str(getattr(e, 'reason', e)))


def _json(method, url, headers=None, data=None):
    try:
        return json.loads(_call(method, url, headers, data) or b'{}')
    except ValueError:
        raise RuntimeError('unexpected answer')


def _parts(token, n, shape):
    parts = token.split(':', n - 1)
    if len(parts) != n or not all(parts):
        raise RuntimeError('use the form ' + shape)
    return parts


SCW_ZONES = ('fr-par-1', 'fr-par-2', 'fr-par-3', 'nl-ams-1', 'nl-ams-2', 'nl-ams-3', 'pl-waw-1', 'pl-waw-2', 'pl-waw-3')


def _scaleway(token):
    out = []
    for z in SCW_ZONES:
        d = _json('GET', 'https://api.scaleway.com/instance/v1/zones/%s/servers?per_page=100' % z, {'X-Auth-Token': token})
        for s in d.get('servers') or []:
            ip = (s.get('public_ip') or {}).get('address') or next((i.get('address') for i in s.get('public_ips') or [] if i.get('address')), '')
            out.append({'name': s.get('name', ''), 'ip': ip or '', 'status': s.get('state', ''), 'size': s.get('commercial_type', '')})
    return out


def _upcloud(token):
    _parts(token, 2, 'username:password (an API user, not your login)')
    head = {'Authorization': 'Basic ' + base64.b64encode(token.encode()).decode()}
    servers = ((_json('GET', 'https://api.upcloud.com/1.3/server', head).get('servers') or {}).get('server')) or []
    out = []
    for i, s in enumerate(servers):
        ip = ''
        if i < DETAIL_CAP and s.get('uuid'):
            try:
                ips = _json('GET', 'https://api.upcloud.com/1.3/server/' + urllib.parse.quote(s['uuid']), head)['server']['ip_addresses']['ip_address']
                ip = next((a['address'] for a in ips if a.get('access') == 'public' and a.get('family') == 'IPv4'), '')
            except (RuntimeError, KeyError, TypeError):
                pass
        out.append({'name': s.get('title') or s.get('hostname', ''), 'ip': ip, 'status': s.get('state', ''), 'size': s.get('plan', '')})
    return out


def sigv4(access, secret, region, service, method, host, path, query, headers, payload, now=None):
    """AWS Signature V4: returns the headers to add (X-Amz-Date, Authorization). `headers` are the ones that are signed besides host and x-amz-date."""
    now = now or datetime.datetime.utcnow()
    amz, day = now.strftime('%Y%m%dT%H%M%SZ'), now.strftime('%Y%m%d')
    signed = dict((k.lower(), str(v).strip()) for k, v in headers.items())
    signed.update({'host': host, 'x-amz-date': amz})
    names = ';'.join(sorted(signed))
    canon = '\n'.join([method, path, query, ''.join('%s:%s\n' % (k, signed[k]) for k in sorted(signed)), names, hashlib.sha256(payload).hexdigest()])
    scope = '%s/%s/%s/aws4_request' % (day, region, service)
    to_sign = '\n'.join(['AWS4-HMAC-SHA256', amz, scope, hashlib.sha256(canon.encode()).hexdigest()])
    k = ('AWS4' + secret).encode()
    for part in (day, region, service, 'aws4_request'):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return {'X-Amz-Date': amz, 'Authorization': 'AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s' % (access, scope, names, sig)}


def _aws(token):
    access, secret, region = _parts(token, 3, 'ACCESS_KEY_ID:SECRET_ACCESS_KEY:region (for example eu-central-1)')
    if not REGION_RE.match(region):
        raise RuntimeError('the region looks wrong (example: eu-central-1)')
    host = 'ec2.%s.amazonaws.com' % region
    body = urllib.parse.urlencode([('Action', 'DescribeInstances'), ('Version', '2016-11-15')]).encode()
    ctype = 'application/x-www-form-urlencoded; charset=utf-8'
    head = sigv4(access, secret, region, 'ec2', 'POST', host, '/', '', {'content-type': ctype}, body)
    head['Content-Type'] = ctype
    try:
        root = ET.fromstring(_call('POST', 'https://%s/' % host, head, body))
    except ET.ParseError:
        raise RuntimeError('unexpected answer')
    for el in root.iter():
        el.tag = el.tag.rsplit('}', 1)[-1]
    out = []
    for i in root.iter('instancesSet'):
        for inst in i.findall('item'):
            tags = dict((t.findtext('key'), t.findtext('value')) for t in inst.iter('item') if t.findtext('key'))
            out.append({'name': tags.get('Name') or inst.findtext('instanceId', ''), 'ip': inst.findtext('ipAddress', ''),
                        'status': inst.findtext('instanceState/name', ''), 'size': inst.findtext('instanceType', '')})
    return out


def _azure(token):
    tenant, client, secret, sub = _parts(token, 4, 'TENANT_ID:CLIENT_ID:CLIENT_SECRET:SUBSCRIPTION_ID')
    if not (GUID_RE.match(tenant) and GUID_RE.match(client) and GUID_RE.match(sub)):
        raise RuntimeError('tenant, client and subscription ids are 36-character GUIDs')
    form = urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': client, 'client_secret': secret, 'scope': 'https://management.azure.com/.default'}).encode()
    tok = _json('POST', 'https://login.microsoftonline.com/%s/oauth2/v2.0/token' % tenant, {'Content-Type': 'application/x-www-form-urlencoded'}, form).get('access_token')
    if not tok:
        raise RuntimeError('no access token')
    url = 'https://management.azure.com/subscriptions/%s/providers/Microsoft.Compute/virtualMachines?api-version=2024-03-01' % sub
    out = []
    while url and len(out) < 500:
        d = _json('GET', url, {'Authorization': 'Bearer ' + tok})
        for v in d.get('value') or []:
            pr = v.get('properties') or {}
            out.append({'name': v.get('name', ''), 'ip': '', 'status': pr.get('provisioningState', ''), 'size': (pr.get('hardwareProfile') or {}).get('vmSize', '')})
        url = d.get('nextLink') if str(d.get('nextLink', '')).startswith('https://management.azure.com/') else None
    return out


OVH_API = 'https://eu.api.ovh.com/1.0'


def _ovh_call(ak, as_, ck, method, path, delta):
    url = OVH_API + path
    ts = str(int(time.time()) + delta)
    sig = '$1$' + hashlib.sha1('+'.join([as_, ck, method, url, '', ts]).encode()).hexdigest()
    return _json(method, url, {'X-Ovh-Application': ak, 'X-Ovh-Consumer': ck, 'X-Ovh-Timestamp': ts, 'X-Ovh-Signature': sig, 'Content-Type': 'application/json'})


def _ovh(token):
    ak, as_, ck = _parts(token, 3, 'APPLICATION_KEY:APPLICATION_SECRET:CONSUMER_KEY (OVHcloud Europe)')
    delta = int(_json('GET', OVH_API + '/auth/time') or 0) - int(time.time())
    out = []
    for pid in (_ovh_call(ak, as_, ck, 'GET', '/cloud/project', delta) or [])[:20]:
        if not re.match(r'^[0-9a-f]{32}$', str(pid)):
            continue
        for i in _ovh_call(ak, as_, ck, 'GET', '/cloud/project/%s/instance' % pid, delta) or []:
            if not isinstance(i, dict):
                continue
            ip = next((a.get('ip') for a in i.get('ipAddresses') or [] if isinstance(a, dict) and a.get('type') == 'public' and a.get('version') == 4), '')
            out.append({'name': i.get('name', ''), 'ip': ip or '', 'status': str(i.get('status', '')).lower(), 'size': i.get('flavorName') or i.get('flavorId', '')})
    return out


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
    'scaleway': {'label': 'Scaleway', 'help': 'Scaleway console > Organization > API keys > Generate API key. Paste the secret key (a UUID); it needs read access to Instances.',
                 'fetch': _scaleway, 'token_label': 'Secret key', 'placeholder': 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx', 'secret': False},
    'upcloud': {'label': 'UpCloud', 'help': 'UpCloud > People > Add subaccount > enable "Allow API connections" (and allow this host\'s IP). Paste username:password.',
                'fetch': _upcloud, 'token_label': 'API user and password', 'placeholder': 'username:password', 'secret': True},
    'aws': {'label': 'Amazon Web Services (EC2)', 'help': 'AWS IAM > Users > Security credentials > Create access key. The user needs ec2:DescribeInstances only. Paste ACCESS_KEY_ID:SECRET_ACCESS_KEY:region.',
            'fetch': _aws, 'token_label': 'Access key, secret and region', 'placeholder': 'AKIA...:secret:eu-central-1', 'secret': True},
    'azure': {'label': 'Microsoft Azure', 'help': 'Azure > App registrations > New (client secret), then give it the Reader role on the subscription. Paste TENANT_ID:CLIENT_ID:CLIENT_SECRET:SUBSCRIPTION_ID. Public IPs are not listed.',
              'fetch': _azure, 'token_label': 'Tenant, client, secret and subscription', 'placeholder': 'tenant-id:client-id:client-secret:subscription-id', 'secret': True},
    'ovh': {'label': 'OVHcloud (Europe)', 'help': 'Create an application at eu.api.ovh.com/createApp, then a consumer key with GET /cloud/*. Paste APPLICATION_KEY:APPLICATION_SECRET:CONSUMER_KEY. Public Cloud instances are listed.',
            'fetch': _ovh, 'token_label': 'Application key, secret and consumer key', 'placeholder': 'app-key:app-secret:consumer-key', 'secret': True},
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
    if p.get('fetch'):
        return p['fetch'](token)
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
    return [{'id': k, 'label': v['label'], 'help': v['help'], 'servers': bool(v.get('key') or v.get('fetch')),
             'token_label': v.get('token_label', 'API token'), 'placeholder': v.get('placeholder', 'API token')} for k, v in PROVIDERS.items()]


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
    if not (SECRET_RE if PROVIDERS[provider].get('secret') else TOKEN_RE).match(token):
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
