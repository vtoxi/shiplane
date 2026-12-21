"""Cloud accounts: add (token tested first), encrypted at rest, list servers, migrate the old Hetzner token, delete.

    python tests/test_clouds.py
"""
import json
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


REAL_GET, REAL_CALL = clouds._get, clouds._call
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


def test_sigv4_matches_the_published_aws_example():
    import datetime
    h = clouds.sigv4('AKIDEXAMPLE', 'wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY', 'us-east-1', 'iam', 'GET', 'iam.amazonaws.com', '/', 'Action=ListUsers&Version=2010-05-08',
                     {'content-type': 'application/x-www-form-urlencoded; charset=utf-8'}, b'', datetime.datetime(2015, 8, 30, 12, 36, 0))
    assert h['X-Amz-Date'] == '20150830T123600Z'
    assert h['Authorization'] == ('AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/iam/aws4_request, SignedHeaders=content-type;host;x-amz-date, '
                                  'Signature=5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7')


def _fake_call(table):
    seen = []

    def call(method, url, headers=None, data=None):
        seen.append((method, url, headers or {}, data))
        for key, answer in table.items():
            if key in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        raise RuntimeError('HTTP 404')
    clouds._call = call
    return seen


def test_scaleway_lists_every_zone_with_the_secret_key_header():
    seen = _fake_call({'zones/fr-par-1/': {'servers': [{'name': 's1', 'public_ip': {'address': '51.1.1.1'}, 'state': 'running', 'commercial_type': 'DEV1-S'}]},
                       'zones/nl-ams-1/': {'servers': [{'name': 's2', 'public_ips': [{'address': '51.2.2.2'}], 'state': 'stopped', 'commercial_type': 'PRO2-S'}]}, '/zones/': {'servers': []}})
    key = '11111111-2222-3333-4444-555555555555'
    c = clouds.add('scaleway', 'scw', key)
    assert c['servers'] == 2 and len(seen) == len(clouds.SCW_ZONES) and seen[0][2]['X-Auth-Token'] == key
    assert [x['ip'] for x in clouds.servers(c['id'])] == ['51.1.1.1', '51.2.2.2']


def test_upcloud_uses_basic_auth_and_reads_the_public_ip_per_server():
    seen = _fake_call({'/server/u1': {'server': {'ip_addresses': {'ip_address': [{'access': 'utility', 'family': 'IPv4', 'address': '10.0.0.5'}, {'access': 'public', 'family': 'IPv4', 'address': '94.1.1.1'}]}}},
                       '/1.3/server': {'servers': {'server': [{'uuid': 'u1', 'title': 'web', 'state': 'started', 'plan': '1xCPU-1GB'}]}}})
    c = clouds.add('upcloud', 'up', 'api-user:p@ss!word#9')
    assert seen[0][2]['Authorization'] == 'Basic ' + __import__('base64').b64encode(b'api-user:p@ss!word#9').decode()
    assert clouds.servers(c['id']) == [{'name': 'web', 'ip': '94.1.1.1', 'status': 'started', 'size': '1xCPU-1GB'}]
    raises(lambda: clouds.add('upcloud', 'up2', 'nocolonhere12'), 'username:password')


def test_aws_signs_describe_instances_and_reads_the_xml():
    xml = (b'<DescribeInstancesResponse xmlns="http://ec2.amazonaws.com/doc/2016-11-15/"><reservationSet><item><instancesSet><item><instanceId>i-0abc</instanceId>'
           b'<instanceState><code>16</code><name>running</name></instanceState><instanceType>t3.micro</instanceType><ipAddress>3.4.5.6</ipAddress>'
           b'<tagSet><item><key>Name</key><value>api-box</value></item></tagSet></item></instancesSet></item></reservationSet></DescribeInstancesResponse>')
    seen = _fake_call({'ec2.eu-central-1.amazonaws.com': xml})
    c = clouds.add('aws', 'aws1', 'AKIAEXAMPLE12345:sec/ret+key9:eu-central-1')
    method, url, head, body = seen[0]
    assert method == 'POST' and b'Action=DescribeInstances' in body and 'SignedHeaders=content-type;host;x-amz-date' in head['Authorization']
    assert 'sec/ret' not in head['Authorization'] and clouds.servers(c['id']) == [{'name': 'api-box', 'ip': '3.4.5.6', 'status': 'running', 'size': 't3.micro'}]
    raises(lambda: clouds.add('aws', 'aws2', 'AKIAEXAMPLE12345:secret99:nowhere'), 'region')


def test_azure_gets_a_token_then_lists_machines_and_follows_only_azure_links():
    g = '12345678-1234-1234-1234-123456789012'
    seen = _fake_call({'/oauth2/v2.0/token': {'access_token': 'AT'},
                       'virtualMachines?api-version': {'value': [{'name': 'vm1', 'properties': {'provisioningState': 'Succeeded', 'hardwareProfile': {'vmSize': 'Standard_B1s'}}}], 'nextLink': 'https://evil.example/steal'}})
    c = clouds.add('azure', 'az', '%s:%s:s3cr3t~value.x:%s' % (g, g, g))
    assert len(seen) == 2 and seen[1][2]['Authorization'] == 'Bearer AT' and not any('evil.example' in x[1] for x in seen)
    assert clouds.servers(c['id'])[0]['size'] == 'Standard_B1s'
    raises(lambda: clouds.add('azure', 'az2', 'a:b:c:d1234567'), 'GUID')


def test_ovh_signs_requests_with_the_server_clock():
    import hashlib
    pid = 'a' * 32
    seen = _fake_call({'/auth/time': 1000000, '/cloud/project/%s/instance' % pid: [{'name': 'o1', 'status': 'ACTIVE', 'flavorName': 'd2-2', 'ipAddresses': [{'ip': '10.0.0.1', 'type': 'private', 'version': 4}, {'ip': '51.9.9.9', 'type': 'public', 'version': 4}]}],
                       '/cloud/project': [pid]})
    c = clouds.add('ovh', 'ovh1', 'appkey123456:appsecret1234:consumerkey12')
    h = seen[2][2]
    want = '$1$' + hashlib.sha1(('appsecret1234+consumerkey12+GET+%s++%s' % (seen[2][1], h['X-Ovh-Timestamp'])).encode()).hexdigest()
    assert h['X-Ovh-Signature'] == want and h['X-Ovh-Application'] == 'appkey123456'
    assert clouds.servers(c['id']) == [{'name': 'o1', 'ip': '51.9.9.9', 'status': 'active', 'size': 'd2-2'}]


def test_a_refused_login_names_the_provider_and_providers_list_their_token_format():
    _fake_call({'api.scaleway.com': RuntimeError('HTTP 403')})
    raises(lambda: clouds.add('scaleway', 'bad', '99999999-2222-3333-4444-555555555555'), 'Scaleway refused the token (HTTP 403)')
    ids = [p['id'] for p in clouds.providers()]
    assert {'scaleway', 'upcloud', 'aws', 'azure', 'ovh'} <= set(ids) and all(p['placeholder'] and p['token_label'] for p in clouds.providers())
    stored = open(os.path.join(CONF, 'clouds.json')).read() if os.path.exists(os.path.join(CONF, 'clouds.json')) else ''
    assert TOKEN not in stored and 'p@ss' not in stored


class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


def _with_urlopen(fn, result):
    import urllib.error
    import urllib.request
    real = urllib.request.urlopen

    def fake(req, timeout=0):
        if isinstance(result, Exception):
            raise result
        return _Resp(result)
    urllib.request.urlopen = fake
    try:
        return fn()
    finally:
        urllib.request.urlopen = real


def test_the_real_http_helpers_turn_every_failure_into_a_short_message():
    import urllib.error
    assert _with_urlopen(lambda: REAL_CALL('GET', 'https://x.example/'), b'ok') == b'ok'
    assert _with_urlopen(lambda: REAL_GET('https://x.example/', 'tok'), b'{"a": 1}') == {'a': 1}
    http = urllib.error.HTTPError('https://x.example/', 401, 'no', {}, None)
    for call in (lambda: REAL_CALL('GET', 'https://x.example/'), lambda: REAL_GET('https://x.example/', 'tok')):
        for err, text in ((http, 'HTTP 401'), (urllib.error.URLError('dns down'), 'dns down')):
            try:
                _with_urlopen(call, err)
            except RuntimeError as e:
                assert text in str(e)
            else:
                raise AssertionError('should fail')
    try:
        _with_urlopen(lambda: REAL_GET('https://x.example/', 'tok'), b'<html>')
    except RuntimeError:
        pass
    else:
        raise AssertionError('html is not json')


def test_odd_answers_never_crash_a_listing():
    clouds._call = REAL_CALL
    _fake_call({'api.scaleway.com': b'<html>not json</html>'})
    raises(lambda: clouds.add('scaleway', 'odd1', '77777777-2222-3333-4444-555555555555'), 'unexpected answer')
    _fake_call({'/1.3/server': {'servers': {'server': [{'uuid': 'u9', 'hostname': 'h', 'state': 'started', 'plan': 'p'}]}}})   # the per-server call answers 404: the IP stays empty
    assert clouds.add('upcloud', 'odd2', 'user:passw0rd!!')['servers'] == 1
    _fake_call({'ec2.': b'<broken'})
    raises(lambda: clouds.add('aws', 'odd3', 'AKIAEXAMPLE12345:secret99:eu-west-1'), 'unexpected answer')
    g = '12345678-1234-1234-1234-123456789012'
    _fake_call({'/oauth2/v2.0/token': {'error': 'invalid_client'}})
    raises(lambda: clouds.add('azure', 'odd4', '%s:%s:secretvalue:%s' % (g, g, g)), 'no access token')
    _fake_call({'/auth/time': 5, '/instance': ['not an object', {'name': 'x', 'ipAddresses': ['junk']}], '/cloud/project': ['../etc', 'b' * 32]})
    assert clouds.add('ovh', 'odd5', 'appkey123456:appsecret1234:consumerkey12')['servers'] == 1     # a project id that is not 32 hex characters is skipped; junk entries are ignored
    _fake_call({'/user/tokens/verify': {'result': {'status': 'disabled'}}})
    clouds._get = lambda url, token: {'result': {'status': 'disabled'}}
    raises(lambda: clouds.add('cloudflare', 'odd6', TOKEN), 'not active')


def test_account_limit_and_a_provider_failing_later():
    clouds._get = fake_get
    items = [{'id': 'c%06x' % i, 'provider': 'hetzner', 'name': 'n%d' % i, 'created': 0, 'token': 'x'} for i in range(clouds.MAX_ACCOUNTS)]
    clouds._save(items)
    raises(lambda: clouds.add('hetzner', 'one more', TOKEN), 'At most')
    clouds._save([])
    c = clouds.add('hetzner', 'later', TOKEN)
    clouds._get = lambda url, token: (_ for _ in ()).throw(RuntimeError('HTTP 500'))
    raises(lambda: clouds.servers(c['id']), 'Hetzner Cloud: HTTP 500')
    clouds._get = fake_get


if __name__ == '__main__':
    run_tests(globals())
