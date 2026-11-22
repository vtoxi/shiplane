# Changelog

## Unreleased

### Added
* **Home** is the new landing page: what needs attention (unhealthy sites, a nearly full disk, server care findings, each with a one-click link), memory/disk/uptime at a glance, a setup checklist that hides itself when done, quick actions and recent activity. The Sites page is now just the list, with Billing below it; Deploy steps are numbered.
* **Simpler navigation**: the sidebar is six areas (Sites, Databases, Apps, Server, Domains, Activity; Manual and Settings in the footer). Related pages are tabs inside their area (Server: Overview, Metrics, Server care, Maintenance, Files, Terminal, Firewall & email, All servers; Sites: Deploy, Migrate; Domains: DNS hosting, Mail; Settings: Integrations, Users). Old links keep working.
* **Full MCP coverage**: a dedicated tool for every portal feature (alerts, users, DNS hosting, mail, Cloudflare, Hetzner, wildcard certificates, firewall power, reboot...). New API key scope **full** for the super-admin areas; browser-only routes stay closed. A test fails if a route has no tool.
* Promote to production is folded away unless the site looks like a staging copy; duplicate Redeploy card removed.
* **MCP Code Mode**: `/mcp?mode=code` (or `SHIPLANE_MCP_MODE=code` locally) offers two tools, `shiplane_search` and `shiplane_execute`, instead of about 100. The AI writes a short snippet in a safe Python subset that calls the tools and returns only what it needs; the tool list drops from ~39 KB to under 2 KB. Same keys, roles, confirmations and Activity log.
* **Test restore** for Postgres backups (on demand, and optionally after every nightly backup): the backup is loaded into a scratch database and dropped again; a failure raises an alert.

* **Firewall & email** page (firewall rules, email check, status page) and the matching with a lock-out guard, command previews and typed confirmation to switch it on/off.
* **Email check** (MX, SPF, DKIM, DMARC) with a fix for every finding.
* **Public status page** behind an unguessable, rotatable link; installable PWA shell.
* **Scoped API keys**: admin, read-only or deploy-only, with optional expiry.
* **MySQL / MariaDB backups**: manual, nightly, off-server, test restore and restore.

* **All servers**: a list of servers with a side-by-side health overview, switching the managed server, and one-click Prepare (adopt) for a fresh Ubuntu/Debian server.
* **Single sign-on** with any OpenID Connect provider (authorization code + PKCE); existing accounts only.
* **Per-site permissions**: limit an admin or viewer to some sites.
* **Staging to production**: promote a site's live release to another site of the same type, with health check and rollback.
* **Care fixes**: preview of the exact commands, a record of applied fixes, and Undo.
* Status page: choose which sites it shows.

* `scripts/setup_github_deploy.py`: one command creates the deploy SSH key, installs it on the server, pins the host key and saves the repository's secrets and variables.
* **GitHub Actions**: `deploy.yml` (deploys Shiplane to your server after the tests pass, pinned host key, optional approval) and the reusable `deploy-site.yml` (deploy a site from any repository with a deploy-only API key); `ci.yml` is callable.

* Sites page: sites are grouped under their main domain in a collapsible row (subdomain count, health, memory); open state is remembered.

* **Migrate: upload a backup from your computer** (Plesk/cPanel .zip, .tgz, .tar.gz, .tar): resumable pieces, progress, pause/cancel, free-space check, file-type check, then straight into the existing analysis.

* **Files** page: browse, create, preview, edit and save files and folders on the server (atomic saves, conflict detection, secrets hidden, roles and read-only areas).

* **Terminal** page: a real root or app-account shell in the browser (xterm.js, pseudo-terminal), reattachable, idle timeout, super admins only, switch-off, audited open/close (never keystrokes).

* **Mail** page: a free mail server (Postfix, Dovecot, Rspamd) with domains, mailboxes, aliases/forwarders/catch-all, autoresponders, DKIM, spam filter (to Junk), relay option, DNS records and check, queue and logs. Tested against the real software (`tests/test_mail_integration.py`).

* **Domain at a registrar** (HosterPK, Namecheap ...): the Deploy page has a switch for "my DNS is at my registrar" (direct HTTPS), Domains has a **Check a domain** tab that reads the real DNS and says what to change, and the manual has the step-by-step guide for both routes (registrar DNS, or this server as the DNS).

* **Delete everything** for a site: also drops its Postgres/MySQL databases and their backups, and removes its Git connection, deploy key, checkout and scheduled tasks.
* **Files: protected folders**: live sites (and their `current`/`releases`), account home folders, folders directly in `/etc` and folders a running program is using show "Protected" and are refused by the server for delete and rename.
* **MCP for AI assistants**: about 100 tools over the existing API for Claude and other MCP clients. Local stdio server (`mcp/shiplane_mcp.py`, `.mcp.json`; URL and key from the environment or `scripts/.env`) and a **hosted endpoint** `POST /mcp` (off by default, switched on by a super admin in Settings, API-key Bearer only, each call made with the caller's own key). Deletes need `confirm`; read-only keys see read-only tools; the Terminal is never reachable.
* `scripts/setup_tailscale.sh` (join a tailnet and serve the app over Tailscale HTTPS, adds the tailnet name to the allowed hostnames) and `scripts/shiplane-tmp-cleanup.sh` (daily `/tmp` and `/var/tmp` cleanup, `--install` for cron).
* `scripts/setup_wireguard.sh`: turn the server into a WireGuard VPN for a phone or laptop (all traffic through the server, IPv4 and IPv6, per-device keys and QR code, `--add`/`--remove`/`--list`, devices isolated from each other).

### Fixed
* Direct-HTTPS sites: `https://www.example.com` (and other redirected names) failed with a certificate error because no certificate was requested for them. They now get one and redirect to the main address. Turning Direct HTTPS on or off for a site now covers its redirect blocks too.
* `install_on_server.py`: when Caddy rejects the new site, it now prints Caddy's own error, lists other Caddy files that define the same address, and puts the previous site file back (it used to hide the reason and delete the file).
* `install_on_server.py`: re-running with a new `--domain` now also updates the allowed hostname (it was left on the old one, so the app refused the new address). New `--direct-https` serves `https://DOMAIN` from the server itself (Let's Encrypt); the default is plain http behind a Cloudflare tunnel.
* `server_perf` test no longer races the server thread that releases its request slot.

### Security
* Terminal: a background sweep now enforces the idle and age limits even when nobody opens the page, and closes shells whose owner was deleted, disabled or is no longer a super admin (or all of them when the Terminal is switched off).
* Settings files (`server.json`, `cloudflare.json`, `dnsproviders.json`) are tightened to owner-only even when they already existed with looser permissions.
* A deploy can no longer publish this app's own settings, data or SSH keys; deploying a folder by path is limited to super admins (admins and API keys upload a zip).
* Wrong-typed or missing request values answer `400` instead of a server error.

### Tests and tooling
* Files, Terminal, Mail, backup upload, domain check and MCP tests are in the unit runner; their modules are in the 95% coverage gate. A drift test fails if an MCP tool points at a route that no longer exists.
* GitHub Actions runs the unit tests and the JavaScript checks on every push and pull request.
* New tests for zip upload, Postgres operations, deploy jobs, every API route (empty and junk requests) and the HTTP security rules; `uploads.py`, `dbops.py` and `deploy.py` are under the 95% coverage gate.
