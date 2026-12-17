"""Every API route is reachable by the AI: it has a dedicated MCP tool, or it is on the short list of routes that are deliberately not exposed.

    python tests/test_mcp_coverage.py
A new route without a tool fails here, so the MCP server cannot silently fall behind the portal.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import run_tests  # noqa: E402
from coderunner import mcp_core, server  # noqa: E402

# Not exposed, with the reason. Everything else needs a tool.
NOT_EXPOSED = {
    # your own browser session
    ('GET', '/api/auth/me'), ('POST', '/api/auth/login'), ('POST', '/api/auth/login-2fa'), ('POST', '/api/auth/activate'), ('POST', '/api/auth/logout'),
    ('POST', '/api/auth/change-password'), ('POST', '/api/auth/2fa/start'), ('POST', '/api/auth/2fa/enable'), ('POST', '/api/auth/2fa/disable'), ('GET', '/api/session'),
    # browser-only on purpose (refuse API keys in server.py): keys, SSO, SSH keys, server list, Terminal, mail install/relay/ports, care undo, MCP switch
    ('POST', '/api/keys/create'), ('POST', '/api/keys/revoke'), ('GET', '/api/keys'), ('POST', '/api/sso'),
    ('POST', '/api/sshkeys/generate'), ('POST', '/api/sshkeys/add'), ('POST', '/api/sshkeys/delete'), ('POST', '/api/clouds/add'), ('POST', '/api/clouds/delete'),
    ('POST', '/api/fleet/select'), ('POST', '/api/fleet/save'), ('POST', '/api/fleet/delete'), ('POST', '/api/fleet/activate'), ('POST', '/api/fleet/adopt'),
    ('POST', '/api/mcp'), ('POST', '/api/mail/install'), ('POST', '/api/mail/relay'), ('POST', '/api/mail/ports'), ('POST', '/api/care/undo'),
    ('GET', '/api/terminal'), ('POST', '/api/terminal/open'), ('POST', '/api/terminal/input'), ('POST', '/api/terminal/resize'), ('POST', '/api/terminal/close'), ('POST', '/api/terminal/settings'),
    # needs the person's own desktop or a browser upload, or is a public hook
    ('POST', '/api/pick-folder'), ('POST', '/api/pick-file'), ('POST', '/api/hooks/git'), ('GET', '/api/public/status'),
    ('POST', '/api/migrate/upload/start'), ('POST', '/api/migrate/upload/complete'), ('POST', '/api/migrate/upload/abort'),
    # covered by a composite tool
    ('GET', '/api/routes'), ('POST', '/api/deploy'),
}


def test_every_route_has_a_tool_or_a_reason():
    have = {(t['method'], t['path']) for t in mcp_core.TOOLS}
    missing = sorted(r for r in server.ROUTES if r not in have and r not in NOT_EXPOSED)
    assert not missing, 'API routes with no MCP tool (add one in mcp_core.py, or list it in NOT_EXPOSED with a reason): %s' % missing


def test_every_tool_points_at_a_real_route():
    bad = sorted((t['name'], t['method'], t['path']) for t in mcp_core.TOOLS if (t['method'], t['path']) not in server.ROUTES)
    assert not bad, bad


def test_tool_names_are_unique_and_destructive_ones_need_confirm():
    names = [t['name'] for t in mcp_core.TOOLS + mcp_core.COMPOSITE]
    assert len(names) == len(set(names))
    for t in mcp_core.TOOLS:
        if t['kind'] == 'd':
            assert 'confirm' in t['props'], t['name']


if __name__ == '__main__':
    run_tests(globals())
