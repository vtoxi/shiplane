"""Cloud accounts: add (token tested first), encrypted at rest, list servers, migrate the old Hetzner token, delete.

    python tests/test_clouds.py
"""
import os
import sys
import tempfile

CONF = tempfile.mkdtemp()
os.environ['CODERUNNER_DATA'] = tempfile.mkdtemp()
os.environ.pop('CODERUNNER_SECRET_KEY', None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import run_tests  # noqa: E402
from coderunner import clouds, config, settings  # noqa: E402

config.CONF = CONF
config.DATA = os.environ['CODERUNNER_DATA']
TOKEN = 'T' * 40
CALLS = []


def fake_get(url, token):
    CALLS.append(url)
    if token != TOKEN:
        raise RuntimeError('HTTP 401')
    if 'hetzner' in url:
        return {'servers': [{'name': 'web-1', 'public_net': {'ipv4': {'ip': '1.2.3.4'}}, 'status': 'running', 'server_type': {'name': 'cx22'}}]}
    if 'digitalocean' in url:
        return {'droplets': [{'name': 'd1', 'networks': {'v4': [{'type': 'private', 'ip_address': '10.0.0.1'}, {'type': 'public', 'ip_address': '5.6.7.8'}]}, 'status': 'active', 'size_slug': 's-1vcpu-1gb'}]}
    if 'cloudflare' in url:
        return {'result': {'status': 'active'}}
    return {}


clouds._get = fake_get


def raises(fn, text):
    try:
        fn()
    except (ValueError, LookupError) as e:
        assert text in str(e), str(e)
        return
    raise AssertionError('expected ' + text)


def test_add_lists_servers_and_hides_token():
    c = clouds.add('hetzner', 'main', TOKEN)
    assert c['servers'] == 1 and 'token' not in c
    assert 'token' not in clouds.list_clouds()[0]
    assert clouds.servers(c['id']) == [{'name': 'web-1', 'ip': '1.2.3.4', 'status': 'running', 'size': 'cx22'}]
    assert TOKEN not in open(os.path.join(CONF, 'clouds.json')).read()
    d = clouds.add('digitalocean', 'do', TOKEN)
    assert clouds.servers(d['id'])[0]['ip'] == '5.6.7.8'
    assert clouds.add('cloudflare', 'cf', TOKEN)['servers'] == 0


def test_bad_input_and_refused_token():
    raises(lambda: clouds.add('nope', 'x', TOKEN), 'Unknown provider')
    raises(lambda: clouds.add('hetzner', '', TOKEN), 'name')
    raises(lambda: clouds.add('hetzner', 'main', TOKEN), 'already')
    raises(lambda: clouds.add('hetzner', 'other', 'short'), 'API token')
    raises(lambda: clouds.add('hetzner', 'other', 'X' * 40), 'refused')


def test_migrate_old_hetzner_token_and_delete():
    os.remove(os.path.join(CONF, 'clouds.json'))
    settings.get = lambda section: {'api_token': TOKEN} if section == 'hetzner' else {}
    items = clouds.list_clouds()
    assert [c['provider'] for c in items] == ['hetzner'] and clouds.servers(items[0]['id'])
    clouds.delete(items[0]['id'])
    assert clouds.list_clouds()[0]['name'] == 'Hetzner (imported)'   # still configured in settings, so it comes back
    raises(lambda: clouds.delete('cffffff'), 'no such')


if __name__ == '__main__':
    run_tests(globals())
