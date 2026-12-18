"""activate.sh rolls back to the previous release when the restart fails or hangs, so the site is never left stopped. Needs bash.

    python tests/test_activate.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import run_tests  # noqa: E402

SCRIPT = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'coderunner', 'remote', 'activate.sh'), encoding='utf-8').read()


def run(fail_release):
    if sys.platform == 'win32':
        raise SystemExit('skipped: needs real symlinks (run on Linux or WSL)')
    """Fake /srv, sudo, timeout and systemctl; the service 'fails' while the release named fail_release is current."""
    root = tempfile.mkdtemp().replace('\\', '/')
    os.makedirs(root + '/srv/app/releases/r1'), os.makedirs(root + '/srv/app/releases/r2'), os.makedirs(root + '/etc/systemd/system')
    open(root + '/etc/systemd/system/app.service', 'w').close()
    os.symlink(root + '/srv/app/releases/r1', root + '/srv/app/current')
    pre = ('sudo() { "$@"; }\ntimeout() { shift; "$@"; }\n'
           'systemctl() { case "$1" in restart) [ "$(basename "$(readlink -f %s/srv/app/current)")" != %s ] ;; is-active) [ "$(basename "$(readlink -f %s/srv/app/current)")" != %s ] && { [ "${2:-}" = --quiet ] || echo active; } || { [ "${2:-}" = --quiet ] || echo failed; return 1; } ;; esac; }\n'
           % (root, fail_release, root, fail_release))
    text = SCRIPT.replace('__NAME__', 'app').replace('__REL__', 'r2').replace('/srv/', root + '/srv/').replace('/etc/', root + '/etc/')
    p = subprocess.run(['bash', '-c', pre + text], capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout, os.path.basename(os.path.realpath(root + '/srv/app/current'))


def test_good_release_becomes_current():
    rc, out, cur = run('none')
    assert rc == 0 and cur == 'r2' and 'active release is now r2' in out, out


def test_failed_restart_rolls_back_to_the_previous_release():
    rc, out, cur = run('r2')
    assert rc == 1 and cur == 'r1' and 'ROLLED BACK to r1, service: active' in out, out


if __name__ == '__main__':
    run_tests(globals())
