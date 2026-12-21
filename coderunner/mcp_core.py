#!/usr/bin/env python3
"""The Shiplane MCP tools and protocol handling, shared by the stdio launcher (mcp/shiplane_mcp.py) and the hosted endpoint (POST /mcp in server.py).

A thin client of Shiplane's own HTTP API: every tool call is an ordinary API request made with the caller's API key, so roles, key scopes, 2FA rules and the
Activity log apply exactly as for any other client. Python standard library only.

    stdio : SHIPLANE_URL + SHIPLANE_KEY from the environment (see mcp/shiplane_mcp.py)
    hosted: handle_remote(message, base_url, key) with the key the caller sent; tools that need the caller's own disk are hidden
"""
import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import codemode

VERSION = '1.3.0'
CTX = threading.local()          # per request in hosted mode: base, key, remote, wait, code


PROTOCOLS = ['2025-06-18', '2025-03-26', '2024-11-05']
READONLY = os.environ.get('SHIPLANE_MCP_READONLY', '') not in ('', '0', 'false')
WAIT = int(os.environ.get('SHIPLANE_MCP_WAIT') or 900)
INSTRUCTIONS = ('Tools to run a Shiplane server: sites, deploys, databases, backups, DNS/domains, server care, mail, firewall, files, Git deploy. '
                'Start with shiplane_status. Tools that start a long job (deploy, backup, upgrade) wait for it and return its log. '
                'Destructive tools need confirm; for a site delete, confirm must be the exact site name. '
                'For anything without a dedicated tool use shiplane_routes then shiplane_api.')
CODE_MODE = os.environ.get('SHIPLANE_MCP_MODE', '').strip().lower() == 'code'
CODE_INSTRUCTIONS = ('Tools to run a Shiplane server (sites, deploys, databases, backups, DNS, care, mail, firewall, files, Git deploy), in Code Mode: '
                     'first find the tools you need with shiplane_search, then call them with shiplane_execute in one short snippet that returns only what you need. '
                     'Start with tool("shiplane_status"). Destructive tools need confirm; for a site delete, confirm must be the exact site name.')
CODE_CALLS = 50                  # API calls one shiplane_execute run may make


class ApiError(Exception):
    pass


# --------------------------------------------------------------------------- HTTP
def remote():
    return bool(getattr(CTX, 'remote', False))


def base_url():
    u = (getattr(CTX, 'base', None) or os.environ.get('SHIPLANE_URL') or '').strip().rstrip('/')
    if not u.startswith(('http://', 'https://')):
        raise ApiError('SHIPLANE_URL is not set (example: https://shiplane.example.com)')
    return u


def call(method, path, query=None, body=None, raw=None, timeout=120):
    key = (getattr(CTX, 'key', None) or os.environ.get('SHIPLANE_KEY', '')).strip()
    if not key:
        raise ApiError('SHIPLANE_KEY is not set (create an API key in Shiplane: Settings > API keys)')
    if not path.startswith('/api/') or '..' in path or '\n' in path:
        raise ApiError('path must start with /api/')
    url = base_url() + path
    q = {k: v for k, v in (query or {}).items() if v is not None and v != ''}
    if q:
        url += ('&' if '?' in url else '?') + urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (dict, list, bool)) else v) for k, v in q.items()})
    data = raw if raw is not None else (json.dumps(body if body is not None else {}).encode() if method == 'POST' else None)
    req = urllib.request.Request(url, data, method=method, headers={'Authorization': 'Bearer ' + key, 'User-Agent': 'shiplane-mcp/' + VERSION,
                                 'Content-Type': 'application/zip' if raw is not None else 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read()
            ctype = r.headers.get('Content-Type', '')
            return json.loads(text or b'null') if 'json' in ctype or not ctype else text.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get('error')
        except ValueError:
            msg = ''
        hint = {401: ' (check the API key)', 403: ' (this API key\'s role is too low for that; super-admin routes and the Terminal are browser-only)'}.get(e.code, '')
        raise ApiError('%s %s failed: HTTP %d %s%s' % (method, path, e.code, msg or e.reason, hint))
    except urllib.error.URLError as e:
        raise ApiError('cannot reach %s: %s' % (base_url(), e.reason))


def wait_job(job, since=0, timeout=None, kind='job'):
    """Follow a Shiplane job until it ends (or the wait runs out). Returns (done, ok, log text)."""
    lines, end = [], time.time() + (timeout if timeout is not None else (getattr(CTX, 'wait', None) or WAIT))
    while True:
        r = call('GET', '/api/job', {'id': job, 'since': since})
        lines += r.get('lines') or []
        since = r.get('next', since)
        if r.get('done'):
            return True, bool(r.get('ok')), '\n'.join(lines)
        if time.time() > end:
            return False, None, '\n'.join(lines)
        time.sleep(2)


# --------------------------------------------------------------------------- tool table
def P(type_, desc, req=False, enum=None, items=None):
    return {'type': type_, 'desc': desc, 'req': req, 'enum': enum, 'items': items}


TOOLS = []     # {name, kind r|w|d, method, path, desc, props}


def tool(_name, _kind, _method, _path, _desc, /, _fixed=None, _spread=None, **props):      # positional-only: tools may have properties called name, path, method...
    TOOLS.append({'name': _name, 'kind': _kind, 'method': _method, 'path': _path, 'desc': _desc, 'props': props, 'fixed': _fixed or {}, 'spread': _spread})


NAME = P('string', 'Site name', True)
CONFIRM = P('boolean', 'Must be true: you are sure', True)

# ---- overview, jobs, logs
tool('shiplane_status', 'r', 'GET', '/api/status', 'Everything at a glance: every site (type, address, up/down, service state, releases, database), the server, runtimes and warnings. Start here.')
tool('shiplane_job', 'r', 'GET', '/api/job', 'Read the log of a background job (deploy, backup, upgrade...). Pass the since value returned earlier to read only new lines.', id=P('string', 'Job id', True), since=P('integer', 'Line to start from (default 0)'))
tool('shiplane_metrics', 'r', 'GET', '/api/metrics', 'Live CPU, memory, disk and load of the server.')
tool('shiplane_metrics_history', 'r', 'GET', '/api/metrics/history', 'The last 24 hours of server metrics.', range=P('string', 'Window, e.g. 1h, 6h, 24h'))
tool('shiplane_activity', 'r', 'GET', '/api/activity', 'The activity log: who did what and when (deploys, deletes, logins, API calls).')
tool('shiplane_logs', 'r', 'GET', '/api/logs', 'Application logs of one site (journal), with level, text and time filters.', name=NAME, lines=P('integer', 'How many lines (default 200)'),
     level=P('string', 'error / warn / info'), q=P('string', 'Only lines containing this text'), since=P('string', 'For example "1 hour ago"'))
tool('shiplane_server_info', 'r', 'GET', '/api/server/info', 'Server details: OS, kernel, uptime, services, containers, packages waiting for upgrade.')
tool('shiplane_disk', 'r', 'GET', '/api/disk', 'Disk usage by area and what can be cleaned safely.')
tool('shiplane_billing', 'r', 'GET', '/api/billing', 'Provider usage and cost information, when a hosting provider is connected.')
tool('shiplane_perf', 'r', 'GET', '/api/perf', 'The performance profile (light/balanced/full) and the app\'s own resource use.')
tool('shiplane_runtimes', 'r', 'GET', '/api/runtimes', 'Installed runtimes (Node, .NET, PHP, Python...) and versions.')
tool('shiplane_health', 'r', 'GET', '/api/health', 'Is Shiplane itself healthy and which version is it.')

# ---- sites
tool('shiplane_site_config', 'r', 'GET', '/api/site/config', 'The saved settings of one site (type, address, port, start command, health check...).', name=NAME)
tool('shiplane_site_env_values', 'r', 'GET', '/api/site/env/values', 'The environment variables of a site WITH their values (may contain secrets).', name=NAME)
tool('shiplane_site_check', 'r', 'POST', '/api/site/check', 'Check now whether a site answers over HTTP (status code and milliseconds).', name=NAME)
tool('shiplane_site_start', 'w', 'POST', '/api/action', 'Start a site\'s service or container.', name=NAME, _fixed={'action': 'start'})
tool('shiplane_site_stop', 'w', 'POST', '/api/action', 'Stop a site\'s service or container (the site goes offline).', name=NAME, _fixed={'action': 'stop'})
tool('shiplane_site_restart', 'w', 'POST', '/api/action', 'Restart a site\'s service or container.', name=NAME, _fixed={'action': 'restart'})
tool('shiplane_site_activate_release', 'w', 'POST', '/api/action', 'Roll back or forward: make an earlier release the live one.', name=NAME, release=P('string', 'Release folder name from shiplane_status', True), _fixed={'action': 'activate'})
tool('shiplane_site_delete', 'd', 'POST', '/api/action', 'DELETE a site: stops it and removes its files, service and address. With purge also deletes its databases, their backups, its Git connection and scheduled tasks. Irreversible.',
     name=NAME, _fixed={'action': 'delete'}, confirm=P('string', 'The exact site name, to confirm', True), purge=P('boolean', 'Also delete databases, backups, Git connection, cron (recommended for a full cleanup)'),
     dropDb=P('boolean', 'Also drop its Postgres database'), unmapCf=P('boolean', 'Also remove its Cloudflare route and DNS record'), unmapDns=P('boolean', 'Also remove its A records at Route 53 / DigitalOcean'), hosts=P('array', 'Hostnames to unmap', items='string'))
tool('shiplane_site_env_set', 'w', 'POST', '/api/site/env', 'Set and/or unset environment variables of a site and restart it. Values are write-only afterwards.', name=NAME,
     set=P('object', 'Variables to set, e.g. {"API_KEY": "..."}'), unset=P('array', 'Variable names to remove', items='string'))
tool('shiplane_site_rename', 'w', 'POST', '/api/site/rename', 'Change the public address (hostname) of a site.', name=NAME, hostname=P('string', 'New hostname', True))
tool('shiplane_site_run', 'w', 'POST', '/api/site/run', 'Run one of the site\'s saved/allowed commands (for example a migration) on the server.', name=NAME, command=P('string', 'The command', True))
tool('shiplane_site_promote', 'w', 'POST', '/api/site/promote', 'Promote staging to production: the live release of site `from` becomes the live release of site `to`, with health gate and automatic rollback.',
     **{'from': P('string', 'Staging site', True), 'to': P('string', 'Production site', True), 'confirm': P('string', 'The production site name', True)})

# ---- deploy
tool('shiplane_deploy_git', 'w', 'POST', '/api/git/deploy', 'Deploy a site from its connected Git repository now (pull, build, release, health check).', name=NAME)
tool('shiplane_git_info', 'r', 'GET', '/api/git', 'Git connection of a site (repository, branch, last deploy), or of all sites.', name=P('string', 'Site name (omit for all)'))
tool('shiplane_git_ci', 'r', 'GET', '/api/git/ci', 'Latest GitHub Actions run on a connected site\'s branch (public repositories); pair with shiplane_git_info for the last deploy.', name=NAME)
tool('shiplane_git_save', 'w', 'POST', '/api/git/save', 'Save a site\'s Git settings (repository, branch, build command, output folder, auto-deploy).', name=NAME, repo=P('string', 'Repository URL'), branch=P('string', 'Branch'), build=P('string', 'npm / none / ...'),
     buildCmd=P('string', 'Build command'), output=P('string', 'Output folder'), auto=P('boolean', 'Deploy on every push'))
tool('shiplane_git_create', 'w', 'POST', '/api/git/create', 'Create a NEW site from a Git repository and deploy it.', app=P('object', 'Site settings: name, hostname, type...', True), git=P('object', 'Git settings: repo, branch, build...', True),
     repo=P('string', 'Repository'), session=P('string', 'Git provider sign-in session id'))
tool('shiplane_git_key', 'w', 'POST', '/api/git/key', 'Create (or show) the deploy key of a site; add its public key to the repository.', name=NAME)
tool('shiplane_git_disconnect', 'd', 'POST', '/api/git/disconnect', 'Remove a site\'s Git connection, its key and its checkout.', name=NAME, confirm=CONFIRM)
tool('shiplane_gitprov_repos', 'r', 'GET', '/api/gitprov/repos', 'Repositories visible to a signed-in GitHub/GitLab session.', session=P('string', 'Session id', True))
tool('shiplane_gitprov_branches', 'r', 'GET', '/api/gitprov/branches', 'Branches of a repository.', session=P('string', 'Session id', True), repo=P('string', 'Repository', True))
tool('shiplane_gitprov_detect', 'r', 'GET', '/api/gitprov/detect', 'Detect the type/build of a repository branch (static, Node, .NET, Docker...).', session=P('string', 'Session id', True), repo=P('string', 'Repository', True), branch=P('string', 'Branch'))
tool('shiplane_gitprov_token', 'w', 'POST', '/api/gitprov/token', 'Sign in to GitHub/GitLab with a personal token (kept in memory for 30 minutes).', provider=P('string', 'github or gitlab', True, ['github', 'gitlab']), token=P('string', 'Personal access token', True))
tool('shiplane_git_webhook', 'w', 'POST', '/api/git/webhook', 'Add the push webhook to the repository of an already connected site, so every push deploys. Sign in first (shiplane_gitprov_token); the sign-in is used once.', name=NAME, session=P('string', 'Session id', True))
tool('shiplane_gitprov_connect', 'w', 'POST', '/api/gitprov/connect', 'One click: connect a site to a repository (deploy key + webhook).', name=NAME, repo=P('string', 'Repository', True), session=P('string', 'Session id', True))
tool('shiplane_apps_catalog', 'r', 'GET', '/api/apps', 'The one-click app catalog (runtimes, databases, WordPress, Laravel, phpMyAdmin...) and what is installed.')
tool('shiplane_apps_install', 'w', 'POST', '/api/apps/install', 'Install an app or runtime from the catalog.', id=P('string', 'Catalog id from shiplane_apps_catalog', True))

# ---- databases and backups
tool('shiplane_databases', 'r', 'GET', '/api/databases', 'Postgres databases with sizes, plus the backup files on the server.')
tool('shiplane_dbengines', 'r', 'GET', '/api/dbengines', 'MySQL/MariaDB and SQL Server status and databases.')
tool('shiplane_database_create', 'w', 'POST', '/api/databases/create', 'Create a Postgres database with its own login.', name=P('string', 'Database name', True), user=P('string', 'Login name'), password=P('string', 'Password (generated when omitted)'))
tool('shiplane_database_backup', 'w', 'POST', '/api/databases/backup', 'Back up one database now.', name=P('string', 'Database name', True), engine=P('string', 'postgres (default) or mysql', False, ['postgres', 'mysql']))
tool('shiplane_database_restore', 'd', 'POST', '/api/databases/restore', 'Restore a database from a backup file (overwrites the current data).', name=P('string', 'Database name', True), file=P('string', 'Backup file name', True), confirm=P('string', 'The database name, to confirm', True))
tool('shiplane_database_verify', 'w', 'POST', '/api/databases/verify', 'Test-restore a backup into a scratch database to prove it is usable.', file=P('string', 'Backup file name', True))
tool('shiplane_database_drop', 'd', 'POST', '/api/databases/drop', 'DROP a Postgres database and its data. Irreversible.', name=P('string', 'Database name', True), confirm=P('string', 'The database name, to confirm', True))
tool('shiplane_backup_delete', 'd', 'POST', '/api/databases/backup-delete', 'Delete one backup file.', file=P('string', 'Backup file name', True), confirm=CONFIRM)
tool('shiplane_mysql_create', 'w', 'POST', '/api/dbengines/mysql/create', 'Create a MySQL/MariaDB database with its own login.', name=P('string', 'Database name', True), user=P('string', 'Login'), password=P('string', 'Password'))
tool('shiplane_mysql_drop', 'd', 'POST', '/api/dbengines/mysql/drop', 'DROP a MySQL/MariaDB database. Irreversible.', name=P('string', 'Database name', True), confirm=P('string', 'The database name', True))
tool('shiplane_backups_schedule', 'r', 'GET', '/api/backups/schedule', 'Nightly backup settings (hour, retention, test restore) and off-server copy status.')
tool('shiplane_backups_schedule_set', 'w', 'POST', '/api/backups/schedule', 'Change the nightly backup schedule.', enabled=P('boolean', 'On/off', True), hour=P('integer', 'Hour 0-23'), keep=P('integer', 'Backups to keep per database'), verify=P('boolean', 'Test-restore after each backup'))
tool('shiplane_backups_run', 'w', 'POST', '/api/backups/run', 'Back up every database now and prune old backups.')

# ---- server operations
tool('shiplane_server_service', 'w', 'POST', '/api/server/service', 'Start, stop, restart, enable or disable an allow-listed system service (caddy, postgresql, redis, docker...).', name=P('string', 'Service', True),
     action=P('string', 'What to do', True, ['start', 'stop', 'restart', 'enable', 'disable']))
tool('shiplane_server_container', 'w', 'POST', '/api/server/container', 'Start, stop or restart a Docker container.', name=P('string', 'Container', True), action=P('string', 'What to do', True, ['start', 'stop', 'restart']))
tool('shiplane_server_upgrade', 'w', 'POST', '/api/server/upgrade', 'Install pending operating system package upgrades (apt). Returns the log.')
tool('shiplane_disk_clean', 'w', 'POST', '/api/disk/clean', 'Free disk space safely (journal, apt cache, old releases...). Pass `what` from shiplane_disk.', what=P('string', 'Which cleanup', True))
tool('shiplane_releases', 'r', 'GET', '/api/releases', 'How many earlier releases each site keeps next to the live one.')
tool('shiplane_releases_set', 'w', 'POST', '/api/releases', 'Set how many earlier releases each site keeps (1-20). Older ones are deleted at the next deploy.', keep=P('integer', 'Earlier releases to keep', True))
tool('shiplane_perf_trim', 'w', 'POST', '/api/perf/trim', 'Trim the app\'s own logs, jobs and caches now.')
tool('shiplane_cron', 'r', 'GET', '/api/cron', 'Scheduled tasks (cron) of a site.', name=P('string', 'Site name'))
tool('shiplane_cron_add', 'w', 'POST', '/api/cron/add', 'Add a scheduled task to a site.', name=NAME, schedule=P('string', 'Cron schedule, e.g. "30 3 * * *"', True), command=P('string', 'The command', True))
tool('shiplane_cron_delete', 'd', 'POST', '/api/cron/delete', 'Remove a scheduled task.', name=NAME, id=P('string', 'Task id from shiplane_cron', True), confirm=CONFIRM)

# ---- care, monitoring
tool('shiplane_care', 'r', 'GET', '/api/care', 'Server care checklist: security, early warnings and what can be fixed.')
tool('shiplane_care_detail', 'r', 'GET', '/api/care/detail', 'Details behind one care card.', id=P('string', 'Care item id', True), path=P('string', 'Folder, when the card needs one'))
tool('shiplane_care_preview', 'r', 'GET', '/api/care/preview', 'Preview exactly what a care fix would do, without doing it.', fix=P('string', 'Fix id', True))
tool('shiplane_monitor', 'r', 'GET', '/api/monitor', 'Uptime monitoring settings and the latest results.')
tool('shiplane_watch', 'r', 'GET', '/api/watch', 'Smart alerts: what is being watched and what fired.')
tool('shiplane_heal', 'r', 'GET', '/api/heal', 'Auto-heal: its settings and what it repaired.')

# ---- domains, DNS, Cloudflare
tool('shiplane_domain_check', 'r', 'GET', '/api/domaincheck', 'Who hosts a domain\'s DNS, where it points, and what to change to point it at this server.', domain=P('string', 'Domain', True), ip=P('string', 'Server IP to compare with'))
tool('shiplane_domains_health', 'r', 'GET', '/api/domains/health', 'Domain and SSL certificate health of every site (expiry, DNS, redirects).')
tool('shiplane_mapping', 'r', 'GET', '/api/mapping', 'Which hostnames are mapped through Cloudflare / DNS providers.')
tool('shiplane_mapping_check', 'r', 'POST', '/api/mapping/check', 'Check hostnames before mapping them (zone found, conflicts).', hosts=P('array', 'Hostnames', True, items='string'))
tool('shiplane_mapping_map', 'w', 'POST', '/api/mapping/map', 'Map hostnames to the server through Cloudflare (tunnel + DNS).', hosts=P('array', 'Hostnames', True, items='string'))
tool('shiplane_mapping_unmap', 'd', 'POST', '/api/mapping/unmap', 'Remove hostnames\' Cloudflare routes and DNS records.', hosts=P('array', 'Hostnames', True, items='string'), confirm=CONFIRM)
tool('shiplane_cloudflare_zones', 'r', 'GET', '/api/cloudflare/zones', 'Cloudflare zones available to the connected token.')
tool('shiplane_cloudflare_connection', 'r', 'GET', '/api/cloudflare/connection', 'Is Cloudflare connected and what the token can do.')
tool('shiplane_dnsproviders', 'r', 'GET', '/api/dnsproviders', 'Connected DNS providers (Route 53, DigitalOcean).')
tool('shiplane_dnsproviders_records', 'r', 'GET', '/api/dnsproviders/records', 'DNS records at a provider.', provider=P('string', 'Provider id', True))
tool('shiplane_dnsproviders_map', 'w', 'POST', '/api/dnsproviders/map', 'Create A records pointing hostnames at this server (Route 53 / DigitalOcean).', hosts=P('array', 'Hostnames', True, items='string'))
tool('shiplane_dnsproviders_unmap', 'd', 'POST', '/api/dnsproviders/unmap', 'Remove those A records.', hosts=P('array', 'Hostnames', True, items='string'), confirm=CONFIRM)
tool('shiplane_wildcards', 'r', 'GET', '/api/wildcards', 'Wildcard certificates (*.domain) that exist.')

# ---- firewall, mail
tool('shiplane_firewall', 'r', 'GET', '/api/firewall', 'Firewall status and rules.')
tool('shiplane_firewall_add', 'w', 'POST', '/api/firewall/add', 'Add a firewall rule. Use preview=true to see the commands first.', action=P('string', 'allow or deny', True, ['allow', 'deny']), port=P('string', 'Port, e.g. 443', True),
     proto=P('string', 'tcp (default) or udp'), **{'from': P('string', 'Source address or "any"')}, preview=P('boolean', 'Only show what would run'))
tool('shiplane_firewall_delete', 'd', 'POST', '/api/firewall/delete', 'Delete a firewall rule (never lock yourself out: preview first).', action=P('string', 'allow or deny', True, ['allow', 'deny']), port=P('string', 'Port', True),
     proto=P('string', 'tcp or udp'), **{'from': P('string', 'Source')}, preview=P('boolean', 'Only show what would run'), confirm=CONFIRM)
tool('shiplane_email_check', 'r', 'GET', '/api/email/check', 'Check a domain\'s email setup: MX, SPF, DKIM, DMARC.', domain=P('string', 'Domain', True), selector=P('string', 'DKIM selector'))
tool('shiplane_mail', 'r', 'GET', '/api/mail', 'The mail server: domains, mailboxes, aliases and health.')
tool('shiplane_mail_dns', 'r', 'GET', '/api/mail/dns', 'The DNS records a mail domain needs (MX, SPF, DKIM, DMARC).', domain=P('string', 'Domain', True))
tool('shiplane_mail_check', 'r', 'GET', '/api/mail/check', 'Check that a mail domain\'s DNS is correct.', domain=P('string', 'Domain', True))
tool('shiplane_mail_account_add', 'w', 'POST', '/api/mail/account/add', 'Create a mailbox.', email=P('string', 'Address', True), password=P('string', 'Password', True), name=P('string', 'Display name'), quota_mb=P('integer', 'Quota in MB'))
tool('shiplane_mail_account_update', 'd', 'POST', '/api/mail/account/update', 'Change or delete a mailbox (op: password, quota, disable, enable, delete).', email=P('string', 'Address', True), op=P('string', 'Operation', True), confirm=P('string', 'The address, for delete'), delete_mail=P('boolean', 'Also delete the stored mail'))
tool('shiplane_mail_alias_add', 'w', 'POST', '/api/mail/alias/add', 'Create an alias that forwards to one or more addresses.', source=P('string', 'Alias address', True), dests=P('array', 'Destination addresses', True, items='string'))
tool('shiplane_mail_alias_remove', 'd', 'POST', '/api/mail/alias/remove', 'Remove an alias.', source=P('string', 'Alias address', True), confirm=CONFIRM)

# ---- files
tool('shiplane_files_list', 'r', 'GET', '/api/files/list', 'List a folder on the server (admins reach /var/www, /srv, /home). Protected folders carry a `lock` reason.', path=P('string', 'Folder path, "/" for the roots', True))
tool('shiplane_files_read', 'r', 'GET', '/api/files/read', 'Read a text file (up to 2 MB) with its modified time.', path=P('string', 'File path', True))
tool('shiplane_files_write', 'w', 'POST', '/api/files/write', 'Write a text file. Pass expect_mtime from shiplane_files_read to avoid overwriting someone else\'s change.', path=P('string', 'File path', True), content=P('string', 'New content', True),
     create=P('boolean', 'Create a new file'), expect_mtime=P('integer', 'Modified time you read'), force=P('boolean', 'Overwrite despite a conflict'))
tool('shiplane_files_mkdir', 'w', 'POST', '/api/files/mkdir', 'Create a folder.', path=P('string', 'Folder path', True))
tool('shiplane_files_rename', 'w', 'POST', '/api/files/rename', 'Rename or move a file or folder. Folders of live sites, account homes and folders in use are refused.', path=P('string', 'Current path', True), name=P('string', 'New name (same folder)'), new_path=P('string', 'New full path (move)'))
tool('shiplane_files_delete', 'd', 'POST', '/api/files/delete', 'Delete a file or folder. Protected folders (live sites, account homes, /etc folders, folders in use) are refused by the server.', path=P('string', 'Path', True), recursive=P('boolean', 'Delete a non-empty folder and everything in it'), confirm=CONFIRM)

# ---- migration
tool('shiplane_migrate_inspect', 'w', 'POST', '/api/migrate/inspect', 'Read a cPanel/Plesk backup on the server (path) or a live account (host) and list its sites and databases.', path=P('string', 'Backup path on the server'), host=P('string', 'Live account host'))
tool('shiplane_migrate_start', 'w', 'POST', '/api/migrate/start', 'Start migrating the chosen sites and databases. Follow with shiplane_migrate_run.', path=P('string', 'Backup path'), host=P('string', 'Live host'), sites=P('array', 'Site names', items='string'), databases=P('array', 'Database names', items='string'))
tool('shiplane_migrate_run', 'r', 'GET', '/api/migrate/run', 'Progress of a migration run.', id=P('string', 'Run id', True), since=P('integer', 'Step to start from'))
tool('shiplane_migrate_active', 'r', 'GET', '/api/migrate/active', 'Is a migration running right now.')


# --------------------------------------------------------------------------- composite tools
def local_zip(folder):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in ('.git', 'node_modules')]
            for f in files:
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, folder))
    return buf.getvalue()


# ---- full coverage: everything else the portal can do. Needs a key with the "full" scope for the super-admin areas
# (the browser-only ones stay browser-only on purpose: API keys, SSO, SSH keys, the server list, the Terminal, mail install/relay/ports, care undo).
def S(desc):
    return P('object', desc)


def OK(what):
    return P('string', 'Must be exactly: ' + what, True)


ID = P('string', 'Id', True)
# -- accounts and policy
tool('shiplane_users', 'r', 'GET', '/api/users', 'Accounts: email, role, status, site limits (login mode).')
tool('shiplane_user_create', 'w', 'POST', '/api/users/create', 'Invite an account (login mode).', email=P('string', 'Email', True), role=P('string', 'viewer / admin / super_admin', True, ['viewer', 'admin', 'super_admin']), email_code=P('boolean', 'Email the sign-in code'))
tool('shiplane_user_update', 'w', 'POST', '/api/users/update', 'Change an account\'s role, status (active/disabled) or the sites it may see.', id=P('integer', 'Account id', True), role=P('string', 'New role'), status=P('string', 'active / disabled'), sites=P('array', 'Site names it is limited to (omit for all)', items='string'))
tool('shiplane_user_reset_code', 'w', 'POST', '/api/users/reset-code', 'Issue a new sign-in code for an account.', id=P('integer', 'Account id', True))
tool('shiplane_user_reset_2fa', 'w', 'POST', '/api/users/reset-2fa', 'Remove an account\'s two-factor setup so they can enrol again.', id=P('integer', 'Account id', True))
tool('shiplane_user_delete', 'd', 'POST', '/api/users/delete', 'Delete an account.', id=P('integer', 'Account id', True), confirm=CONFIRM)
tool('shiplane_policy_set', 'w', 'POST', '/api/policy', 'Require two-factor sign-in for every account (or not).', require_2fa=P('boolean', 'Require 2FA', True))
tool('shiplane_mcp_status', 'r', 'GET', '/api/mcp', 'Is the hosted MCP endpoint switched on.')
# -- connection, fleet, keys (read-only views)
tool('shiplane_connection_test', 'w', 'POST', '/api/test-connection', 'Test an SSH/local connection with the given settings (host, user, port, auth, key, password).', _spread='settings', settings=S('host, user, port, auth, key, mode...'))
tool('shiplane_connection_set', 'd', 'POST', '/api/config', 'CHANGE which server Shiplane manages and how it logs in (host, user, port, auth key|password, key path, password, mode ssh|local, domains). Wrong values cut the app off from the server.', _spread='settings', settings=S('The new connection settings'), confirm=CONFIRM)
tool('shiplane_fleet', 'r', 'GET', '/api/fleet', 'The servers this Shiplane knows about.')
tool('shiplane_fleet_overview', 'r', 'GET', '/api/fleet/overview', 'Health of every server at a glance.')
tool('shiplane_sshkeys', 'r', 'GET', '/api/sshkeys', 'Stored SSH keys (names and fingerprints only).')
tool('shiplane_clouds', 'r', 'GET', '/api/clouds', 'Saved cloud accounts (Hetzner, DigitalOcean, Vultr, Linode, Scaleway, UpCloud, AWS EC2, Azure, OVHcloud, Cloudflare); names only, never tokens.')
tool('shiplane_clouds_servers', 'r', 'GET', '/api/clouds/servers', 'Live servers (name, IP, status, size) of one cloud account.', id=P('string', 'Cloud account id', True))
tool('shiplane_sso', 'r', 'GET', '/api/sso', 'Single sign-on settings (secrets hidden).')
tool('shiplane_app_address', 'r', 'GET', '/api/app-address', 'The address this Shiplane itself is served on.')
tool('shiplane_app_address_set', 'd', 'POST', '/api/app-address', 'Move Shiplane\'s own address to another hostname.', hostname=P('string', 'New hostname', True), confirm=CONFIRM)
# -- alerts, monitoring, healing
tool('shiplane_alerts', 'r', 'GET', '/api/alerts', 'Alert channels (Discord, Slack, Telegram, email, webhook): which are set up. Secrets hidden.')
tool('shiplane_alerts_set', 'w', 'POST', '/api/alerts', 'Set alert channels. Empty string removes a channel.', discord_url=P('string', 'Discord webhook URL'), slack_url=P('string', 'Slack webhook URL'), telegram_token=P('string', 'Telegram bot token'),
     telegram_chat=P('string', 'Telegram chat id'), email_user=P('string', 'SMTP user'), email_password=P('string', 'SMTP password'), email_to=P('string', 'Send alerts to'), webhook_url=P('string', 'Generic webhook URL'), webhook_secret=P('string', 'Webhook signing secret'))
tool('shiplane_alerts_test', 'w', 'POST', '/api/alerts/test', 'Send a test alert to every configured channel.')
tool('shiplane_monitor_set', 'w', 'POST', '/api/monitor', 'Switch uptime checks on/off and set how often they run.', enabled=P('boolean', 'On or off'), interval=P('integer', 'Seconds between rounds'))
tool('shiplane_watch_set', 'w', 'POST', '/api/watch', 'Switch smart alert types on/off. values = {"disk": true, ...} (names from shiplane_watch).', values=S('name -> true/false'))
tool('shiplane_heal_set', 'w', 'POST', '/api/heal', 'Switch auto-heal repairs on/off. values = {"restart": true, ...} (names from shiplane_heal).', values=S('name -> true/false'))
tool('shiplane_perf_set', 'w', 'POST', '/api/perf', 'Choose the performance profile.', profile=P('string', 'light / balanced / full', True, ['light', 'balanced', 'full']))
tool('shiplane_statuspage', 'r', 'GET', '/api/statuspage', 'The public status page settings.')
tool('shiplane_statuspage_set', 'w', 'POST', '/api/statuspage', 'Configure the public status page.', enabled=P('boolean', 'Publish it'), title=P('string', 'Title'), sites=P('array', 'Sites to show', items='string'), rotate=P('boolean', 'Make a new secret link'))
# -- backups off-site, server power, firewall switch
tool('shiplane_backups_offsite_set', 'w', 'POST', '/api/backups/offsite', 'Save the S3-compatible bucket for off-site backups (endpoint, bucket, region, access_key, secret_key, prefix). An empty bucket removes it.', _spread='settings', settings=S('endpoint, bucket, region, access_key, secret_key, prefix'))
tool('shiplane_backups_offsite_test', 'w', 'POST', '/api/backups/offsite/test', 'Test the off-site bucket with a small upload.')
tool('shiplane_server_reboot', 'd', 'POST', '/api/server/reboot', 'REBOOT the server (everything is offline for a minute or two).', confirm=OK('reboot'))
tool('shiplane_firewall_power', 'd', 'POST', '/api/firewall/power', 'Turn the firewall on or off. preview=true shows what would happen. Never lock yourself out.', on=P('boolean', 'true = on', True), preview=P('boolean', 'Only show the plan'), confirm=OK('firewall'))
# -- databases
tool('shiplane_mssql_create', 'w', 'POST', '/api/dbengines/mssql/create', 'Create a SQL Server database and login inside its container.', container=P('string', 'Container', True), name=P('string', 'Database', True), user=P('string', 'Login', True), password=P('string', 'Password', True), sa_password=P('string', 'The sa password', True))
tool('shiplane_mssql_drop', 'd', 'POST', '/api/dbengines/mssql/drop', 'DROP a SQL Server database.', container=P('string', 'Container', True), name=P('string', 'Database', True), sa_password=P('string', 'The sa password', True), confirm=OK('the database name'))
# -- migration
tool('shiplane_migrate_prepare', 'w', 'POST', '/api/migrate/prepare', 'Analyse an uploaded cPanel/Plesk backup that is already on the server.', id=P('string', 'Upload id', True))
tool('shiplane_migrate_uploads', 'r', 'GET', '/api/migrate/upload/list', 'Backups already on the server, ready to migrate.')
tool('shiplane_migrate_upload_status', 'r', 'GET', '/api/migrate/upload/status', 'Progress of a chunked upload.', id=P('string', 'Upload id', True))
tool('shiplane_migrate_upload_delete', 'd', 'POST', '/api/migrate/upload/delete', 'Delete an uploaded backup from the server.', file=P('string', 'File name', True), confirm=CONFIRM)
# -- mail (install/relay/ports are browser-only)
tool('shiplane_mail_domain_add', 'w', 'POST', '/api/mail/domain/add', 'Add a mail domain (creates its DKIM key).', domain=P('string', 'Domain', True), selector=P('string', 'DKIM selector'))
tool('shiplane_mail_domain_remove', 'd', 'POST', '/api/mail/domain/remove', 'Remove a mail domain and its mailboxes.', domain=P('string', 'Domain', True), confirm=OK('the domain'))
tool('shiplane_mail_options', 'w', 'POST', '/api/mail/options', 'Mail server options (spam filter, webmail, limits...).', options=S('Option name -> value'))
tool('shiplane_mail_queue', 'r', 'GET', '/api/mail/queue', 'The outgoing mail queue.')
tool('shiplane_mail_queue_op', 'w', 'POST', '/api/mail/queue', 'Retry, hold or delete a queued message.', id=P('string', 'Queue id (or "all")', True), op=P('string', 'retry / delete / hold', True))
tool('shiplane_mail_logs', 'r', 'GET', '/api/mail/logs', 'Recent mail server log lines.', lines=P('integer', 'How many (default 200)'))
tool('shiplane_mail_port25', 'w', 'POST', '/api/mail/port25', 'Check whether this server can reach other mail servers on port 25.')
# -- care
tool('shiplane_care_action', 'w', 'POST', '/api/care/action', 'Ban or unban an IP in fail2ban.', action=P('string', 'ban / unban', True), ip=P('string', 'IP address', True), confirm=OK('apply'))
tool('shiplane_care_fix', 'w', 'POST', '/api/care/fix', 'Apply one server care fix (see shiplane_care_preview first).', fix=P('string', 'Fix id', True), confirm=OK('apply'))
# -- git provider sign-in
tool('shiplane_gitprov', 'r', 'GET', '/api/gitprov', 'GitHub/GitLab sign-in state.')
tool('shiplane_gitprov_device', 'w', 'POST', '/api/gitprov/device', 'Start a GitHub/GitLab device login: returns a code the person types at the provider.', provider=P('string', 'github / gitlab', True))
tool('shiplane_gitprov_poll', 'w', 'POST', '/api/gitprov/poll', 'Check whether the person finished the device login.', session=P('string', 'Session from device', True))
tool('shiplane_gitprov_forget', 'w', 'POST', '/api/gitprov/forget', 'Sign out of the git provider.', session=P('string', 'Session', True))
tool('shiplane_gitprov_oauth', 'w', 'POST', '/api/gitprov/oauth', 'Save the OAuth client ids for the device login (public identifiers).', values=S('github / gitlab client ids'))
# -- Cloudflare, Hetzner, DNS providers, wildcards, mapping
tool('shiplane_cloudflare_verify', 'r', 'GET', '/api/cloudflare/verify', 'Verify the saved Cloudflare token and tunnel.')
tool('shiplane_cloudflare_discover', 'w', 'POST', '/api/cloudflare/discover', 'List the accounts and tunnels a Cloudflare token can use.', token=P('string', 'API token', True), account_id=P('string', 'Account id'))
tool('shiplane_cloudflare_connect', 'w', 'POST', '/api/cloudflare/connect', 'Connect Cloudflare (token is stored write-only).', token=P('string', 'API token', True), account_id=P('string', 'Account id', True), tunnel_id=P('string', 'Tunnel id', True))
tool('shiplane_cloudflare_disconnect', 'd', 'POST', '/api/cloudflare/disconnect', 'Disconnect Cloudflare.', confirm=CONFIRM)
tool('shiplane_hetzner', 'r', 'GET', '/api/hetzner', 'Hetzner connection and server cost.')
tool('shiplane_hetzner_connect', 'w', 'POST', '/api/hetzner/connect', 'Connect Hetzner (read-only token).', token=P('string', 'API token', True))
tool('shiplane_hetzner_disconnect', 'd', 'POST', '/api/hetzner/disconnect', 'Disconnect Hetzner.', confirm=CONFIRM)
tool('shiplane_dnsprovider_connect', 'w', 'POST', '/api/dnsproviders/connect', 'Connect Route 53 or DigitalOcean for DNS.', provider=P('string', 'route53 / digitalocean', True, ['route53', 'digitalocean']), creds=S('Provider credentials (route53: access_key, secret_key; digitalocean: token)'), ip=P('string', 'Server IP the A records point at'))
tool('shiplane_dnsprovider_disconnect', 'd', 'POST', '/api/dnsproviders/disconnect', 'Disconnect a DNS provider.', provider=P('string', 'route53 / digitalocean', True), confirm=CONFIRM)
tool('shiplane_wildcard_issue', 'w', 'POST', '/api/wildcards/issue', 'Issue a Let\'s Encrypt wildcard certificate (*.zone) with a connected DNS provider.', zone=P('string', 'Zone', True), email=P('string', 'Contact email', True))
tool('shiplane_wildcard_remove', 'd', 'POST', '/api/wildcards/remove', 'Remove a wildcard certificate.', zone=P('string', 'Zone', True), confirm=OK('the zone'))
tool('shiplane_mapping_replace', 'd', 'POST', '/api/mapping/replace', 'Replace an existing Cloudflare DNS record for a hostname so it points at this server.', host=P('string', 'Hostname', True), confirm=OK('the hostname'))
# -- DNS hosting (NSD on this server)
tool('shiplane_dns', 'r', 'GET', '/api/dns', 'DNS hosting: zones, nameservers, whether changes are applied.')
tool('shiplane_dns_status', 'r', 'GET', '/api/dns/status', 'Is the DNS server running and reachable (ports 53).')
tool('shiplane_dns_zone', 'r', 'GET', '/api/dns/zone', 'All records of one zone.', domain=P('string', 'Domain', True))
tool('shiplane_dns_nameservers_set', 'w', 'POST', '/api/dns/nameservers', 'Set the nameserver names (1-2) and the SOA contact (ns, contact).', _spread='settings', settings=S('{"ns": ["ns1.example.com", "ns2.example.com"], "contact": "hostmaster@example.com"}'))
tool('shiplane_dns_zone_create', 'w', 'POST', '/api/dns/zone', 'Create a zone, with default records pointing at an IP.', domain=P('string', 'Domain', True), ip=P('string', 'Server IP'))
tool('shiplane_dns_zone_delete', 'd', 'POST', '/api/dns/zone/delete', 'Delete a zone and all its records.', domain=P('string', 'Domain', True), confirm=OK('the domain'))
tool('shiplane_dns_record_set', 'w', 'POST', '/api/dns/record', 'Add or change a record (saved; goes live with shiplane_dns_apply).', domain=P('string', 'Domain', True), name=P('string', 'Record name (@ for the root)', True), type=P('string', 'A, AAAA, CNAME, MX, TXT, NS, SRV, CAA', True), value=P('string', 'Value', True), ttl=P('integer', 'TTL seconds'), id=P('string', 'Existing record id to change'))
tool('shiplane_dns_record_delete', 'd', 'POST', '/api/dns/record/delete', 'Delete one record.', domain=P('string', 'Domain', True), id=P('string', 'Record id', True), confirm=CONFIRM)
tool('shiplane_dns_apply', 'w', 'POST', '/api/dns/apply', 'Publish the saved zones to the DNS server (validated first).')
tool('shiplane_dns_ports', 'd', 'POST', '/api/dns/ports', 'Open DNS (53) or web (80/443) ports in the firewall.', which=P('string', 'dns / web', True), confirm=OK('open'))
tool('shiplane_dns_direct', 'd', 'POST', '/api/dns/direct', 'Serve a site directly over HTTPS from this server (no Cloudflare tunnel) or switch it back.', name=NAME, on=P('boolean', 'true = direct', True), confirm=OK('the site name'))
# -- folders on the server
tool('shiplane_fs_list', 'r', 'GET', '/api/fs/list', 'List folders on the server (for choosing a deploy source).', path=P('string', 'Folder path'))
tool('shiplane_fs_mkdir', 'w', 'POST', '/api/fs/mkdir', 'Create a folder on the server.', path=P('string', 'Folder path', True))


DEPLOY_FIELDS = ('type', 'hostname', 'port', 'dll', 'start', 'build', 'cport', 'dockerfile', 'postgresDb', 'redirectFrom', 'healthPath', 'healthStatus', 'runtime')


def deploy_folder(a):
    folder, site = os.path.expanduser(str(a.get('folder') or '')), str(a.get('site') or '')
    if not os.path.isdir(folder) or not site:
        raise ApiError('folder must be an existing folder on the machine running this MCP server, and site is required')
    app = {'name': site, 'mapCf': False}
    known = next((s for s in call('GET', '/api/status').get('sites', []) if s.get('name') == site), None)
    if known:
        app.update({k: v for k, v in (known.get('meta') or {}).items() if k in DEPLOY_FIELDS})
    app.update({k: a[k] for k in DEPLOY_FIELDS if a.get(k) not in (None, '')})
    if not app.get('type') or not app.get('hostname'):
        raise ApiError('This site does not exist yet: pass type and hostname for the first deploy')
    app['source'] = call('POST', '/api/upload', raw=local_zip(folder), timeout=600)['path']
    job = call('POST', '/api/deploy', body=app)['job']
    return job_result(job, a)


def job_result(job, a):
    if a.get('wait') is False:
        return {'job': job, 'note': 'started; follow it with shiplane_job'}
    done, ok, log = wait_job(job)
    return {'job': job, 'done': done, 'ok': ok, 'log': log[-6000:], **({} if done else {'note': 'still running: follow it with shiplane_job'})}


def generic_api(a):
    method = str(a.get('method') or 'GET').upper()
    if method not in ('GET', 'POST'):
        raise ApiError('method must be GET or POST')
    path = str(a.get('path') or '')
    if method == 'POST' and READONLY:
        raise ApiError('read-only mode (SHIPLANE_MCP_READONLY is set): POST is disabled')
    if path.startswith('/api/terminal'):
        raise ApiError('The Terminal is browser-only (super admins) and is not available through API keys')
    return call(method, path, query=a.get('query'), body=a.get('body') if method == 'POST' else None)


def routes(_a):
    return call('GET', '/api/routes')


COMPOSITE = [
    {'name': 'shiplane_deploy_folder', 'kind': 'w', 'desc': 'Deploy a folder from the machine running this MCP server to a site: zips it, uploads it, starts the deploy and returns the log (rolls back automatically if the health check fails). '
     'An existing site keeps its saved settings; a first deploy needs type and hostname.', 'fn': deploy_folder, 'local': True,
     'props': {'folder': P('string', 'Folder to deploy (local path)', True), 'site': P('string', 'Site name', True), 'type': P('string', 'static / node / dotnet / php / command / docker (first deploy)'),
               'hostname': P('string', 'Public address (first deploy)'), 'port': P('integer', 'App port'), 'start': P('string', 'Node start file or command'), 'build': P('string', 'Build command'), 'dll': P('string', '.NET dll'),
               'healthPath': P('string', 'Health check path'), 'healthStatus': P('integer', 'Expected status'), 'runtime': P('string', 'Runtime version'), 'postgresDb': P('boolean', 'Create a Postgres database'),
               'wait': P('boolean', 'Wait for the deploy to finish (default true)')}},
    {'name': 'shiplane_routes', 'kind': 'r', 'desc': 'List every API route of this Shiplane and the role it needs. Use it to find routes that have no dedicated tool, then call them with shiplane_api.', 'fn': routes, 'props': {}},
    {'name': 'shiplane_api', 'kind': 'w', 'desc': 'Call any Shiplane API route directly (GET or POST). For things without a dedicated tool; check shiplane_routes first. The Terminal is not reachable this way.', 'fn': generic_api,
     'props': {'method': P('string', 'GET or POST', True, ['GET', 'POST']), 'path': P('string', 'Route path starting with /api/', True), 'query': P('object', 'Query string parameters'), 'body': P('object', 'JSON body for POST')}},
]


# --------------------------------------------------------------------------- Code Mode (two tools instead of ~100; see codemode.py)
def code_mode():
    return CODE_MODE or bool(getattr(CTX, 'code', False))


def tool_spec():
    """Every tool the caller can use, as plain data for the snippets: what shiplane_search searches."""
    kinds = {'r': 'read', 'w': 'write', 'd': 'destructive'}
    out = []
    for t in visible():
        params = {}
        for k, p in t['props'].items():
            params[k] = {'type': p['type'], 'description': p['desc']}
            if p['req']:
                params[k]['required'] = True
            if p['enum']:
                params[k]['enum'] = p['enum']
        d = {'name': t['name'], 'kind': kinds[t['kind']], 'description': t['desc'], 'params': params}
        if 'path' in t:
            d.update(method=t['method'], path=t['path'])
        out.append(d)
    return out


def code_seconds():
    return 60 if remote() else WAIT + 60


def code_output(value, printed):
    if printed and value is None:
        return printed
    out = {'printed': printed, 'result': value} if printed else value

    def plain(o):
        try:
            return list(o)                       # sets, tuples, ranges, dict views
        except TypeError:
            return str(o)
    return out if isinstance(out, str) else json.dumps(out, indent=1, ensure_ascii=False, default=plain)


def run_code(a, funcs):
    try:
        return code_output(*codemode.run(a.get('code'), funcs, {'tools': tool_spec()}, code_seconds()))
    except codemode.CodeError as e:
        raise ApiError(str(e))


def code_search(a):
    return run_code(a, {'routes': lambda: routes({})})


def code_execute(a):
    calls = [0]

    def counted(fn):
        def wrapper(*args, **kw):
            calls[0] += 1
            if calls[0] > CODE_CALLS:
                raise codemode.Limit('more than %d API calls in one run: split the work' % CODE_CALLS)
            return fn(*args, **kw)
        return wrapper

    def tool_(_name, _args=None, /, **kw):          # positional-only: tool arguments are often called name
        if _name in CODE_FNS:
            raise ApiError('call Shiplane tools here, not the Code Mode tools')
        return run_tool(_name, dict(_args or {}, **kw))

    def api(method, path, query=None, body=None):
        return run_tool('shiplane_api', {'method': method, 'path': path, 'query': query, 'body': body})   # hidden in read-only mode, like the tool
    return run_code(a, {'tool': counted(tool_), 'api': counted(api), 'routes': counted(lambda: routes({}))})


CODE_PROP = {'code': P('string', 'The Python snippet', True)}
CODE_TOOLS = [
    {'name': 'shiplane_search', 'kind': 'r', 'fn': code_search, 'props': CODE_PROP,
     'desc': 'Find the Shiplane tools you need. `code` is a short Python snippet (a safe subset: no imports) run against `tools`: a list of every tool as '
             '{name, kind: read|write|destructive, description, params: {name: {type, description, required?, enum?}}, method?, path?}. routes() lists every raw '
             'API route. The last expression (or a variable named result) is returned; print() works too. '
             'Example: [(t["name"], t["description"], t["params"]) for t in tools if "backup" in t["name"]]'},
    {'name': 'shiplane_execute', 'kind': 'w', 'fn': code_execute, 'props': CODE_PROP,
     'desc': 'Run a short Python snippet (a safe subset: no imports, no files) that calls Shiplane and returns only what you need. '
             'tool(name, {args}) or tool(name, key=value) calls any tool from shiplane_search, with the same arguments and confirm rules (long jobs are followed and '
             'return their log); api(method, path, query=None, body=None) calls any /api/ route; tools and routes() as in shiplane_search. Chain calls, loop and '
             'filter in one run; return the last expression or set result. A failing call raises: catch it with try/except Exception as e (e is the message). '
             'At most %d API calls per run. Example: [s["name"] for s in tool("shiplane_status")["sites"]]' % CODE_CALLS},
]
CODE_FNS = {t['name']: t for t in CODE_TOOLS}


def schema(props):
    s = {'type': 'object', 'properties': {}, 'required': []}
    for k, p in props.items():
        d = {'type': p['type'], 'description': p['desc']}
        if p['enum']:
            d['enum'] = p['enum']
        if p['type'] == 'array':
            d['items'] = {'type': p['items'] or 'string'}
        s['properties'][k] = d
        if p['req']:
            s['required'].append(k)
    if not s['required']:
        del s['required']
    return s


def visible():
    for t in TOOLS + COMPOSITE:
        if (READONLY or getattr(CTX, 'readonly', False)) and t['kind'] != 'r':
            continue
        if remote() and t.get('local'):
            continue                                  # needs the caller's own disk: not available through the hosted endpoint
        yield t


def listing():
    out = []
    readonly = READONLY or getattr(CTX, 'readonly', False)
    for t in (CODE_TOOLS if code_mode() else visible()):
        ann = {'readOnlyHint': t['kind'] == 'r', 'destructiveHint': t['kind'] == 'd', 'openWorldHint': False}
        if t['name'] in ('shiplane_api', 'shiplane_execute'):
            ann['destructiveHint'] = not readonly
            ann['readOnlyHint'] = readonly
        out.append({'name': t['name'], 'description': t['desc'], 'inputSchema': schema(t['props']), 'annotations': ann})
    return out


def run_tool(name, a):
    if code_mode() and name in CODE_FNS:
        return CODE_FNS[name]['fn'](a or {})
    t = next((t for t in visible() if t['name'] == name), None)
    if not t:
        raise ApiError('unknown tool (or hidden by read-only mode): %s' % name)
    a = a or {}
    for k, p in t['props'].items():
        if p['req'] and a.get(k) in (None, ''):
            raise ApiError('missing required argument: %s' % k)
    if t['kind'] == 'd' and not a.get('confirm'):
        raise ApiError('%s deletes or overwrites data: pass confirm (true, or the exact name it asks for) to proceed' % name)
    if 'fn' in t:
        return t['fn'](a)
    wait = a.get('wait')
    a = {k: v for k, v in a.items() if k in t['props']}
    if t.get('spread'):                                  # the tool's free-form object IS the request body (connection, bucket, nameserver settings...)
        extra = {k: v for k, v in a.items() if k not in (t['spread'], 'confirm')}
        a = dict(a.get(t['spread']) or {}, **extra)
    if t['method'] == 'GET':
        return call('GET', t['path'], query=a)
    a.update(t.get('fixed') or {})
    if name == 'shiplane_site_delete':
        if a.get('confirm') != a.get('name'):
            raise ApiError('confirm must be exactly the site name (%s)' % a.get('name'))
        a['dropDb'] = bool(a.get('dropDb') or a.get('purge'))
    r = call('POST', t['path'], body=a, timeout=300)
    if isinstance(r, dict) and isinstance(r.get('job'), str):          # deploy, backup, upgrade, promote...: follow the job so the answer holds the log
        return job_result(r['job'], {'wait': wait})
    return r


# --------------------------------------------------------------------------- MCP (JSON-RPC)
def respond(m):
    """One JSON-RPC message in, the response dict out (None for a notification)."""
    method, mid, params = m.get('method'), m.get('id'), m.get('params') or {}
    if mid is None:
        return None                             # notification (initialized, cancelled...): nothing to answer
    try:
        if method == 'initialize':
            want = params.get('protocolVersion')
            result = {'protocolVersion': want if want in PROTOCOLS else PROTOCOLS[0], 'capabilities': {'tools': {'listChanged': False}},
                      'serverInfo': {'name': 'shiplane', 'version': VERSION},
                      'instructions': (CODE_INSTRUCTIONS if code_mode() else INSTRUCTIONS) + (' READ-ONLY: nothing can be changed.' if READONLY or getattr(CTX, 'readonly', False) else '')}
        elif method == 'ping':
            result = {}
        elif method == 'tools/list':
            result = {'tools': listing()}
        elif method == 'tools/call':
            try:
                out = run_tool(params.get('name'), params.get('arguments'))
                text = out if isinstance(out, str) else json.dumps(out, indent=1, ensure_ascii=False)
                result = {'content': [{'type': 'text', 'text': text[:200000]}], 'isError': isinstance(out, dict) and out.get('ok') is False and 'log' in out}
            except ApiError as e:
                result = {'content': [{'type': 'text', 'text': str(e)}], 'isError': True}
        else:
            return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found: %s' % method}}
        return {'jsonrpc': '2.0', 'id': mid, 'result': result}
    except Exception as e:                      # a bug must not kill the connection
        return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32603, 'message': 'internal error: %s' % e}}


def handle_remote(message, base, key, readonly=False, wait=25, code=False):
    """Hosted endpoint: answer one message on behalf of the caller whose API key is `key`, calling the API at `base`. code=True serves Code Mode (/mcp?mode=code)."""
    CTX.base, CTX.key, CTX.remote, CTX.readonly, CTX.wait, CTX.code = base, key, True, readonly, wait, code
    try:
        return respond(message)
    finally:
        for k in ('base', 'key', 'remote', 'readonly', 'wait', 'code'):
            setattr(CTX, k, None)


def send(msg):
    sys.stdout.write(json.dumps(msg, separators=(',', ':')) + '\n')
    sys.stdout.flush()


def main():
    if '--version' in sys.argv:
        print(VERSION)
        return
    if '--list-tools' in sys.argv:
        for t in visible():
            print('%s  [%s]' % (t['name'], t['kind']))
        return
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            send({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}})
            continue
        if isinstance(m, dict):
            out = respond(m)
            if out is not None:
                send(out)
