# Handoff (2026-12-07)

## State
- `main` is at `aee1867` (pushed) and deployed to shiplane.uk (Hetzner 65.109.160.94, app in /opt/coderunner, service `coderunner`, deploy with `python scripts/install_on_server.py --domain shiplane.uk --admin-email <owner email>`).
- Done this session:
  - Per-user server pick (super admins): `fleet.select/selected_cfg`, `server.cfg()` follows it, sidebar Server dropdown, All servers "Manage" vs "Make default" (751460b).
  - Installer domain-conflict check matches the whole address (751460b).
  - All servers overview: one unreachable server no longer breaks the list; default server probed with live config (aee1867).
- Oracle free VM "oracle-free" (129.146.171.30, user `ubuntu`, VM.Standard.E2.1.Micro 1 GB) is added to Shiplane's server list and reachable (key `/opt/coderunner/.ssh/id_ed25519` on Hetzner, pub `...rB3K shiplane-fleet`). Local PC key `~/.ssh/oracle_ed25519` also works. It already runs Caddy + a coderunner service.
- Oracle leftovers you may want to remove in the console: Run Command `add-ssh-key` (never ran), IAM policy `shiplane-runcommand`, dynamic group `shiplane-instance`, serial console connection on the instance.
- Uncommitted: `docs/private/CONNECTIONS_PLAN.md` (the plan below) and this file. Untracked, not ours: `pi-setup/`, `setup.sh`.

## Next steps (owner asked for all of these)
1. **SaaS milestone 1: connections** -> follow `docs/private/CONNECTIONS_PLAN.md`. Decisions made: connections first (tenancy/billing later); SSH keys stored encrypted; clouds: Hetzner, OCI, DigitalOcean, AWS, Cloudflare (many accounts) and other major providers. Professional UI with help texts (generate / paste / upload keys), everything configurable in the portal, MCP + code-mode friendly. Start with `vault.py` + `sshkeys.py` + runner `key_id`, then `clouds.py` migrating `cloudflare.json`, the Hetzner token (`billing.py`, `/api/hetzner*`) and `dnsproviders.json`.
2. **Sidebar UX**: owner finds the sidebar menu confusing; redesign grouping/labels in `web/js/main.js` (nav list ~line 35) using the kit in `web/js/kit.js`.
3. **File browser**: make it as complete as Plesk/cPanel (`web/js/pages/files.js`, `coderunner/files.py`): upload (drag-drop, folders), download/zip, extract archives, permissions/chmod, multi-select, copy/move, search, editor improvements.
- Optional earlier request: n8n + Uptime Kuma on the Oracle micro (setup.sh in repo root has a Docker compose draft; skip Coolify/Ollama/Open WebUI, 1 GB RAM; add swap).

## Key files
`coderunner/fleet.py`, `coderunner/server.py` (routes, `cfg()`), `coderunner/runner.py` (ssh command), `coderunner/config.py`, `coderunner/mcp_core.py` (tool table; `tests/test_mcp.py` forbids super_admin routes as tools), `web/js/main.js`, `web/js/pages/fleet.js`, `tests/test_fleet.py`.
Tests: `python tests/run_unit_tests.py`, `node tests/check_js.mjs`. Known Windows-only failures: test_fleet password-file mode, test_mcp env-file, 3 in test_install_script.
