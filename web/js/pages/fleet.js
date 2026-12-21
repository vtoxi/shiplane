// Fleet: every server in one list, side by side health, switch the one being managed, and adopt a fresh server.
import { h, fill, Button, Badge, Card, Table, EmptyState, Alert, PageHeader, Field, Input, Select, Segmented, Textarea, Console, Skeleton, confirmDialog, openModal, showText, toast } from '../kit.js';
import { api } from '../api.js';
import { attempt, watchJob } from '../util.js';

export function FleetPage() {
  const body = h('div', { class: 'space-y-6' }, Skeleton(4));
  let rows = [];
  let keys = [];
  let cl = { clouds: [], providers: [] };

  async function load() {
    try {
      const [list, ov, kl, cc] = await Promise.all([api('/api/fleet'), api('/api/fleet/overview'), api('/api/sshkeys'), api('/api/clouds')]);
      keys = kl.keys;
      cl = cc;
      rows = list.servers.map((s) => Object.assign({}, s, ov.servers.find((o) => o.id === s.id) || {}, { mine: s.id === list.selected }));
      draw();
    } catch (e) { fill(body, Alert({ tone: 'bad', title: 'Could not load the servers' }, e.message)); }
  }

  async function adopt(s) {
    const c = await confirmDialog({ title: `Prepare ${s.name} for Shiplane?`, message: 'Installs the tools Shiplane needs and the Caddy web server, and creates its deploy folders. It does not change SSH, the firewall or existing sites. Safe to run again.', confirmLabel: 'Prepare server', requireText: 'adopt' });
    if (!c.confirmed) return;
    const r = await attempt(api('/api/fleet/adopt', { id: s.id, confirm: 'adopt' }));
    if (!r) return;
    const con = Console({ lines: [] });
    openModal({ title: `Preparing ${s.name}`, body: con.el, size: 'lg' });
    const res = await watchJob(r.job, con);
    toast(res.ok ? 'Server is ready' : 'Failed: read the log', { tone: res.ok ? 'ok' : 'bad' });
    await load();
  }

  function edit(s, seed) {                                  // seed: {name, host} from a cloud account, to prefill a new server
    const f = { name: Input({ value: s ? s.name : (seed ? seed.name : ''), placeholder: 'web-1' }), host: Input({ value: s ? s.host : (seed ? seed.host : ''), placeholder: 'server.example.com', mono: true }), user: Input({ value: s ? s.user : 'root', mono: true }),
      port: Input({ type: 'number', value: String(s ? s.port : 22) }), auth: Select({ value: s ? s.auth : 'key', options: [{ value: 'key', label: 'SSH key' }, { value: 'password', label: 'Password' }] }),
      keyId: Select({ value: s && s.key_id ? s.key_id : (keys.length && !s ? keys[0].id : ''), options: keys.map((k) => ({ value: k.id, label: `${k.name} (${k.fingerprint.slice(7, 19)})` })).concat([{ value: '', label: 'A key file on the Shiplane host (path)' }]) }),
      key: Input({ value: s && s.key ? s.key : '~/.ssh/id_ed25519', mono: true }), pw: Input({ type: 'password', placeholder: s && s.hasPassword ? 'saved - leave empty to keep' : '', autocomplete: 'off' }) };
    const m = openModal({ title: s ? `Edit ${s.name}` : 'Add a server', body: h('div', { class: 'grid gap-4 sm:grid-cols-2' }, Field({ label: 'Name' }, f.name), Field({ label: 'Host' }, f.host), Field({ label: 'User' }, f.user), Field({ label: 'SSH port' }, f.port),
      Field({ label: 'Sign in with' }, f.auth), Field({ label: 'SSH key', hint: 'Keys you saved below. The server must have its public key in ~/.ssh/authorized_keys.' }, f.keyId),
      Field({ label: 'SSH key path', hint: 'Only when "key file" is picked above.' }, f.key), Field({ label: 'Password' }, f.pw)),
      actions: [Button({ label: 'Save', variant: 'primary', onClick: async () => {
        const r = await attempt(api('/api/fleet/save', { id: s ? s.id : undefined, name: f.name.value, host: f.host.value, user: f.user.value, port: Number(f.port.value), auth: f.auth.value, key_id: f.keyId.value || undefined, key: f.keyId.value ? '' : f.key.value, password: f.pw.value }), 'Saved');
        if (r) { m.close(); await load(); }
      } })] });
  }

  function addKey() {
    const name = Input({ placeholder: 'my-laptop' });
    const priv = Textarea({ rows: 8, placeholder: '-----BEGIN OPENSSH PRIVATE KEY-----' });
    const file = h('input', { type: 'file', class: 'text-sm', onChange: async (e) => { const fl = e.target.files[0]; if (fl) { priv.value = await fl.text(); if (!name.value) name.value = fl.name.replace(/[^A-Za-z0-9._-]/g, '-').slice(0, 40); } } });
    const paste = h('div', { class: 'space-y-3', hidden: true }, Field({ label: 'Private key', hint: 'Paste it, or pick the file (for example ~/.ssh/id_ed25519, not the .pub). Stored encrypted and never shown again. Keys with a passphrase are refused.' }, priv), file);
    const help = h('p', { class: 'text-sm text-muted' }, 'Shiplane makes a new ed25519 key pair. You then add its public key to each server (the install command is shown), or paste it in your cloud console when creating a server: Hetzner (Security > SSH keys), DigitalOcean (Settings > Security), AWS (EC2 > Key pairs > Import), Oracle (Add SSH keys when creating the instance).');
    let mode = 'generate';
    const seg = Segmented({ value: mode, options: [{ value: 'generate', label: 'Generate new' }, { value: 'paste', label: 'Paste or upload' }], onChange: (v) => { mode = v; paste.hidden = v !== 'paste'; help.hidden = v === 'paste'; } });
    const m = openModal({ title: 'Add an SSH key', body: h('div', { class: 'space-y-4' }, seg, Field({ label: 'Name' }, name), help, paste),
      actions: [Button({ label: 'Save key', variant: 'primary', onClick: async () => {
        const r = await attempt(mode === 'generate' ? api('/api/sshkeys/generate', { name: name.value }) : api('/api/sshkeys/add', { name: name.value, private: priv.value }), 'Key saved');
        if (!r) return;
        m.close();
        showKey(r);
        await load();
      } })] });
  }

  const showKey = (k) => showText({ title: `Public key: ${k.name}`, description: 'Run this on the server as the SSH user (or paste the key line into your cloud console):', text: k.install });

  function keysCard() {
    return Card({ title: 'SSH keys', subtitle: 'Keys Shiplane signs in with. Private keys are stored encrypted on the Shiplane host and are never shown again.',
      actions: Button({ label: 'Add a key', icon: 'plus', size: 'sm', onClick: addKey }), bodyClass: '' },
      Table({
        columns: [
          { label: 'Key', render: (k) => h('div', {}, h('div', { class: 'font-medium' }, k.name), h('div', { class: 'font-mono text-xs text-muted' }, `${k.type} ${k.fingerprint}`)) },
          { label: 'Used by', class: 'text-muted', render: (k) => (k.usedBy.length ? k.usedBy.join(', ') : '-') },
          { label: '', class: 'text-right', render: (k) => h('div', { class: 'flex justify-end gap-2' },
            Button({ label: 'Public key', icon: 'copy', size: 'sm', onClick: () => showKey(k) }),
            Button({ icon: 'trash', iconOnly: true, size: 'sm', variant: 'ghost', title: 'Delete key', onClick: async () => {
              const c = await confirmDialog({ title: `Delete ${k.name}?`, message: 'The private key is erased from Shiplane. Servers keep the public key until you remove it there.', confirmLabel: 'Delete', requireText: k.name });
              if (c.confirmed && await attempt(api('/api/sshkeys/delete', { id: k.id }), 'Deleted')) await load();
            } })) },
        ],
        rows: keys, empty: EmptyState({ icon: 'lock', title: 'No saved keys', body: 'Generate one here, or paste a key you already use.' }),
      }));
  }

  function addCloud() {
    const provider = Select({ value: cl.providers[0].id, options: cl.providers.map((p) => ({ value: p.id, label: p.label })) });
    const name = Input({ placeholder: 'personal' });
    const token = Input({ type: 'password', placeholder: 'API token', autocomplete: 'off', mono: true });
    const tokenLabel = h('label', { class: 'label' }, 'API token');
    const help = h('p', { class: 'text-sm text-muted' });
    const sync = () => {                                   // each provider names what to paste (some need several values in one line)
      const p = cl.providers.find((x) => x.id === provider.value);
      help.textContent = p.help; tokenLabel.textContent = p.token_label; token.placeholder = p.placeholder;
    };
    provider.addEventListener('change', sync); sync();
    const m = openModal({ title: 'Add a cloud account', body: h('div', { class: 'space-y-4' }, Field({ label: 'Provider' }, provider), Field({ label: 'Name', hint: 'Your label, e.g. the account or project.' }, name), help, h('div', {}, tokenLabel, token, h('p', { class: 'hint' }, 'Tested now, then stored encrypted and never shown again.'))),
      actions: [Button({ label: 'Test and save', variant: 'primary', onClick: async () => {
        const r = await attempt(api('/api/clouds/add', { provider: provider.value, name: name.value, token: token.value }), 'Account saved');
        if (r) { m.close(); await load(); }
      } })] });
  }

  const safeName = (n) => String(n || 'server').replace(/[^A-Za-z0-9 ._-]/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(0, 40) || 'server';

  async function showServers(c) {
    const r = await attempt(api('/api/clouds/servers?id=' + encodeURIComponent(c.id)));
    if (!r) return;
    const have = new Set(rows.map((x) => x.host));
    const m = openModal({ title: `Servers in ${c.name}`, size: 'lg',
      description: 'Add to Shiplane opens the Add a server form filled in; you pick how to sign in and save it.',
      body: Table({
        columns: [
          { label: 'Server', render: (x) => h('div', {}, h('div', { class: 'font-medium' }, x.name), h('div', { class: 'font-mono text-xs text-muted' }, x.ip || 'no public IP')) },
          { label: 'Status', class: 'text-muted', render: (x) => x.status || '-' },
          { label: 'Size', class: 'text-muted', render: (x) => x.size || '-' },
          { label: '', class: 'text-right', render: (x) => (have.has(x.ip) ? Badge('in Shiplane', 'ok')
            : x.ip ? Button({ label: 'Add to Shiplane', icon: 'plus', size: 'sm', onClick: () => { m.close(); edit(null, { name: safeName(x.name), host: x.ip }); } }) : '') },
        ],
        rows: r.servers, empty: EmptyState({ icon: 'server', title: 'No servers', body: 'This account has no servers.' }),
      }) });
  }

  function cloudsCard() {
    return Card({ title: 'Cloud accounts', subtitle: `${cl.providers.map((p) => p.label).join(', ')}: as many accounts as you like. Tokens are stored encrypted and never shown again. Open an account's servers to add them to Shiplane.`,
      actions: Button({ label: 'Add an account', icon: 'plus', size: 'sm', onClick: addCloud }), bodyClass: '' },
      Table({
        columns: [
          { label: 'Account', render: (c) => h('div', { class: 'font-medium' }, c.name) },
          { label: 'Provider', class: 'text-muted', render: (c) => c.label },
          { label: '', class: 'text-right', render: (c) => h('div', { class: 'flex justify-end gap-2' },
            c.provider === 'cloudflare' ? null : Button({ label: 'Servers', icon: 'server', size: 'sm', onClick: () => showServers(c) }),
            Button({ icon: 'trash', iconOnly: true, size: 'sm', variant: 'ghost', title: 'Remove account', onClick: async () => {
              const k = await confirmDialog({ title: `Remove ${c.name}?`, message: 'The token is erased from Shiplane. Nothing changes at the provider.', confirmLabel: 'Remove' });
              if (k.confirmed && await attempt(api('/api/clouds/delete', { id: c.id }), 'Removed')) await load();
            } })) },
        ],
        rows: cl.clouds, empty: EmptyState({ icon: 'cloud', title: 'No cloud accounts', body: 'Add one to list its servers and import them.' }),
      }));
  }

  const pct = (v) => (v == null ? '-' : `${v}%`);
  function draw() {
    fill(body,
      Card({ title: 'Servers', subtitle: 'Manage picks the server every other page shows for you only; other people keep theirs. The default server is what everyone else sees, and what uptime checks, backups and auto-heal follow (changing it resets the uptime history).',
        actions: Button({ label: 'Add a server', icon: 'plus', variant: 'primary', size: 'sm', onClick: () => edit(null) }), bodyClass: '' },
        Table({
          columns: [
            { label: 'Server', render: (s) => h('div', {}, h('div', { class: 'font-medium' }, s.name, s.mine ? Badge('managing', 'ok') : null, s.active ? Badge('default') : null), h('div', { class: 'font-mono text-xs text-muted' }, `${s.user || ''}@${s.host || 'this computer'}`)) },
            { label: 'Status', render: (s) => (s.ok === false ? Badge('unreachable', 'bad') : s.problems && s.problems.length ? Badge(s.problems[0], 'warn') : Badge('healthy', 'ok')) },
            { label: 'Sites', class: 'text-muted', render: (s) => (s.sites == null ? '-' : s.sites) },
            { label: 'Memory', class: 'text-muted', render: (s) => pct(s.mem) },
            { label: 'Disk', class: 'text-muted', render: (s) => pct(s.disk) },
            { label: '', class: 'text-right', render: (s) => h('div', { class: 'flex flex-wrap justify-end gap-2' },
              s.mine ? null : Button({ label: 'Manage', size: 'sm', onClick: async () => { if (await attempt(api('/api/fleet/select', { id: s.id }), `Now managing ${s.name}`)) { location.hash = '#/sites'; location.reload(); } } }),
              s.active ? null : Button({ label: 'Make default', size: 'sm', variant: 'ghost', onClick: async () => {
                const c = await confirmDialog({ title: `Make ${s.name} the default?`, message: 'Everyone without their own pick will manage this server, and uptime checks, backups and auto-heal will follow it.', confirmLabel: 'Make default' });
                if (c.confirmed && await attempt(api('/api/fleet/activate', { id: s.id }), `${s.name} is the default`)) await load();
              } }),
              s.ok !== false && s.caddy === false ? Button({ label: 'Prepare', size: 'sm', variant: 'primary', onClick: () => adopt(s) }) : null,
              Button({ label: 'Edit', size: 'sm', variant: 'ghost', onClick: () => edit(s) }),
              s.active ? null : Button({ icon: 'trash', iconOnly: true, size: 'sm', variant: 'ghost', title: 'Remove from the list', onClick: async () => {
                const c = await confirmDialog({ title: `Remove ${s.name}?`, message: 'Only removes it from this list. The server itself is not touched.', confirmLabel: 'Remove' });
                if (c.confirmed && await attempt(api('/api/fleet/delete', { id: s.id }), 'Removed')) await load();
              } })) },
          ],
          rows, empty: EmptyState({ icon: 'server', title: 'No servers yet', body: 'Add one to start.' }),
        })),
      cloudsCard(),
      keysCard(),
      rows.some((s) => s.problems && s.problems.length > 1) ? Alert({ tone: 'warn', title: 'Some servers need attention' }, rows.filter((s) => s.problems && s.problems.length).map((s) => `${s.name}: ${s.problems.join(', ')}`).join(' | ')) : null);
  }
  load();
  return { el: h('div', { class: 'space-y-6 animate-fade-up' }, PageHeader({ title: 'Servers', description: 'All your servers in one place. Add a fresh one, prepare it with one click, and switch between them.' }), body) };
}
