"""SSH keys kept by Shiplane: generate, paste or upload a private key once; it is stored encrypted (vault.py) and never shown again.

A server entry with `key_id` logs in with that key: runner.command() asks key_file() for a 0600 copy just before ssh runs.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time

from . import config, vault
from .runner import NOWIN

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$')
ID_RE = re.compile(r'^k[0-9a-f]{6}$')
MAX_KEYS = 50
MAX_LEN = 16000


def _file():
    return os.path.join(config.CONF, 'keys.json')


def _load():
    try:
        with open(_file(), encoding='utf-8') as f:
            return json.load(f).get('keys', [])
    except (OSError, ValueError, AttributeError):
        return []


def _save(keys):
    os.makedirs(config.CONF, exist_ok=True)
    fd = os.open(_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        config._owner_only(fd)
        json.dump({'keys': keys}, f, indent=1)


def fingerprint(public):
    try:
        blob = base64.b64decode(public.split()[1], validate=True)
    except (IndexError, ValueError):
        raise ValueError('That does not look like an SSH public key')
    return 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')


def _keygen(*args):
    try:
        p = subprocess.run(['ssh-keygen'] + list(args), capture_output=True, timeout=30, creationflags=NOWIN, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise RuntimeError('ssh-keygen is not installed on the Shiplane host (install OpenSSH)')
    out = (p.stdout or b'') + (p.stderr or b'')
    return p.returncode, out.decode('utf-8', 'replace') if isinstance(out, bytes) else out


def _check_name(keys, name):
    name = str(name or '').strip()
    if not NAME_RE.match(name):
        raise ValueError('Give the key a name (letters, numbers, spaces, . _ -)')
    if any(k['name'].lower() == name.lower() for k in keys):
        raise ValueError('There is already a key with that name')
    if len(keys) >= MAX_KEYS:
        raise ValueError('At most %d keys' % MAX_KEYS)
    return name


def _store(keys, name, private, public):
    entry = {'id': 'k' + secrets.token_hex(3), 'name': name, 'public': public, 'fingerprint': fingerprint(public),
             'type': public.split()[0], 'created': int(time.time()), 'private': vault.encrypt(private)}
    keys.append(entry)
    _save(keys)
    return _public(entry)


def generate(name):
    """A new ed25519 key pair made on the Shiplane host; returns the public half to put on servers."""
    keys = _load()
    name = _check_name(keys, name)
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, 'k')
        rc, out = _keygen('-q', '-t', 'ed25519', '-N', '', '-C', 'shiplane-' + re.sub(r'[^A-Za-z0-9._-]', '-', name), '-f', path)
        if rc:
            raise RuntimeError('ssh-keygen failed: ' + out.strip()[-200:])
        with open(path, encoding='utf-8') as f:
            private = f.read()
        with open(path + '.pub', encoding='utf-8') as f:
            public = f.read().strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return _store(keys, name, private, public)


def add(name, private):
    """Keep an existing private key (pasted or uploaded). Checked with ssh-keygen; keys with a passphrase are refused."""
    keys = _load()
    name = _check_name(keys, name)
    private = str(private or '').replace('\r\n', '\n').strip() + '\n'
    if len(private) > MAX_LEN or 'PRIVATE KEY-----' not in private:
        raise ValueError('Paste the whole private key, from -----BEGIN ... PRIVATE KEY----- to the END line')
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, 'k')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(private)
        rc, out = _keygen('-y', '-P', '', '-f', path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc:
        if 'passphrase' in out.lower():
            raise ValueError('This key is protected by a passphrase. Remove it first (ssh-keygen -p -f yourkey) or generate a new key here')
        raise ValueError('That private key could not be read: ' + out.strip()[-160:])
    return _store(keys, name, private, out.strip().splitlines()[-1])


def _users():
    """key id -> names of the servers that log in with it."""
    from . import fleet
    used = {}
    for s in fleet.list_servers()['servers']:
        if s.get('key_id'):
            used.setdefault(s['key_id'], []).append(s['name'])
    return used


def _public(k, used=None):
    out = {x: k[x] for x in ('id', 'name', 'public', 'fingerprint', 'type', 'created')}
    out['install'] = "mkdir -p ~/.ssh && echo '%s' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys" % k['public']
    out['usedBy'] = (used or {}).get(k['id'], [])
    return out


def list_keys():
    used = _users()
    return [_public(k, used) for k in _load()]


def exists(kid):
    return any(k['id'] == kid for k in _load())


def _cache(kid):
    return os.path.join(config.DATA, '.sshkeys', kid)


def delete(kid):
    keys = _load()
    k = next((k for k in keys if k['id'] == kid), None)
    if not k:
        raise LookupError('no such key')
    users = _users().get(kid)
    if users:
        raise ValueError('This key is used by: %s. Pick another key for those servers first.' % ', '.join(users))
    keys.remove(k)
    _save(keys)
    try:
        os.remove(_cache(kid))
    except OSError:
        pass


def key_file(kid):
    """Path of an owner-only copy of the private key for ssh -i.
    ponytail: the decrypted copy stays in DATA/.sshkeys until the key is deleted; write it per call to a tmpfs if that matters."""
    if not ID_RE.match(str(kid)):
        raise RuntimeError('SSH key id looks wrong')
    k = next((k for k in _load() if k['id'] == kid), None)
    if not k:
        raise RuntimeError('The SSH key picked for this server was deleted. Pick another key in All servers')
    folder = os.path.dirname(_cache(kid))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = _cache(kid)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        config._owner_only(fd)
        f.write(vault.decrypt(k['private']))
    return path
