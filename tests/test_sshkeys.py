"""Vault encryption and saved SSH keys (generate, paste, guard, use by the runner). Needs ssh-keygen on PATH.

    python tests/test_sshkeys.py
"""
import json
import os
import shutil
import sys
import tempfile

CONF = tempfile.mkdtemp()
os.environ['CODERUNNER_DATA'] = tempfile.mkdtemp()
os.environ.pop('CODERUNNER_SECRET_KEY', None)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import run_tests  # noqa: E402
from coderunner import config, fleet, runner, sshkeys, vault  # noqa: E402

config.CONF = CONF
config.SERVER_FILE = os.path.join(CONF, 'server.json')
config.DATA = os.environ['CODERUNNER_DATA']


def raises(fn, text, kinds=(ValueError, LookupError, RuntimeError)):
    try:
        fn()
    except kinds as e:
        assert text in str(e), str(e)
        return
    raise AssertionError('expected ' + text)


def reset():
    for f in os.listdir(CONF):
        p = os.path.join(CONF, f)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    os.environ.pop('CODERUNNER_SECRET_KEY', None)


def test_vault_round_trip_and_tamper():
    blob = vault.encrypt('hello ünïcode ' * 20)
    assert blob.startswith('v1:') and 'hello' not in blob and vault.decrypt(blob) == 'hello ünïcode ' * 20
    assert vault.encrypt('x') != vault.encrypt('x')                         # fresh nonce each time
    assert os.path.isfile(os.path.join(CONF, '.vault-key'))
    import base64
    raw = bytearray(base64.b64decode(blob[3:]))
    raw[20] ^= 1
    raises(lambda: vault.decrypt('v1:' + base64.b64encode(bytes(raw)).decode()), 'damaged')
    raises(lambda: vault.decrypt('plain'), 'not a vault')
    raises(lambda: vault.decrypt('v1:AAAA'), 'damaged')
    os.environ['CODERUNNER_SECRET_KEY'] = 'ab' * 32                           # another key: old secrets no longer open
    raises(lambda: vault.decrypt(blob), 'vault key changed')
    assert vault.decrypt(vault.encrypt('y')) == 'y'
    os.environ['CODERUNNER_SECRET_KEY'] = 'short'
    raises(lambda: vault.encrypt('y'), '64 hex')


def test_generate_list_and_use():
    k = sshkeys.generate('laptop key')
    assert k['type'] == 'ssh-ed25519' and k['fingerprint'].startswith('SHA256:') and 'authorized_keys' in k['install'] and 'private' not in k
    stored = json.load(open(os.path.join(CONF, 'keys.json')))['keys'][0]
    assert 'PRIVATE KEY' not in json.dumps(stored) and stored['private'].startswith('v1:')
    raises(lambda: sshkeys.generate('Laptop Key'), 'already a key')
    raises(lambda: sshkeys.generate('bad/name'), 'Give the key a name')
    path = sshkeys.key_file(k['id'])
    assert 'OPENSSH PRIVATE KEY' in open(path).read()
    if os.name != 'nt':
        assert oct(os.stat(path).st_mode & 0o777) == '0o600'
    cmd = runner.command({'mode': 'ssh', 'auth': 'key', 'key_id': k['id'], 'user': 'u', 'host': 'h'}, 'x')
    assert cmd[cmd.index('-i') + 1] == path and 'IdentitiesOnly=yes' in cmd
    raises(lambda: sshkeys.key_file('k000000'), 'was deleted')
    raises(lambda: sshkeys.key_file('../x'), 'looks wrong')


def test_add_pasted_key_and_refusals():
    k = sshkeys.generate('src')
    private = open(sshkeys.key_file(k['id'])).read()
    k2 = sshkeys.add('copy', private.replace('\n', '\r\n'))
    assert k2['public'].split()[1] == k['public'].split()[1] and k2['fingerprint'] == k['fingerprint']
    raises(lambda: sshkeys.add('x', 'hello'), 'whole private key')
    raises(lambda: sshkeys.add('y', '-----BEGIN OPENSSH PRIVATE KEY-----\ngarbage\n-----END OPENSSH PRIVATE KEY-----'), 'could not be read')
    tmp = tempfile.mkdtemp()
    sshkeys._keygen('-q', '-t', 'ed25519', '-N', 'secret-pass', '-f', os.path.join(tmp, 'p'))
    raises(lambda: sshkeys.add('z', open(os.path.join(tmp, 'p')).read()), 'passphrase')
    raises(lambda: sshkeys.fingerprint('ssh-ed25519 !!!'), 'public key')


def test_server_with_key_id_and_delete_guard():
    config.save_server({'mode': 'ssh', 'auth': 'key', 'host': 'main.example.com', 'user': 'deploy', 'key': '~/.ssh/k', 'port': 22, 'domains': []})
    k = sshkeys.generate('fleet')
    raises(lambda: fleet.save({'name': 'w', 'host': 'w.example.com', 'user': 'deploy', 'auth': 'key', 'key_id': 'k123456'}), 'saved SSH keys')
    raises(lambda: config.check_server({'host': 'h', 'user': 'u', 'key_id': 'nope'}), 'key id looks wrong')
    s = fleet.save({'name': 'w', 'host': 'w.example.com', 'user': 'deploy', 'auth': 'key', 'key_id': k['id'], 'key': '~/.ssh/ignored'})
    assert s['key_id'] == k['id'] and s['key'] == ''
    assert sshkeys.list_keys()[0]['usedBy'] == ['w']
    raises(lambda: sshkeys.delete(k['id']), 'used by: w')
    fleet.delete(s['id'])
    sshkeys.key_file(k['id'])
    sshkeys.delete(k['id'])
    assert sshkeys.list_keys() == [] and not os.path.exists(sshkeys._cache(k['id']))
    raises(lambda: sshkeys.delete(k['id']), 'no such key', (LookupError,))
    assert 'key_id' not in config.check_server({'host': 'h', 'user': 'u', 'auth': 'password', 'password': 'p', 'key_id': k['id']})


if __name__ == '__main__':
    run_tests(globals(), before=reset)
