// Home: what needs you right now, how the server is doing, and what to set up next. Everything else is one click away.
import { h, fill, Button, Badge, Card, Stat, EmptyState, Alert, PageHeader, Skeleton, icon } from '../kit.js';
import { store, subscribe, refresh } from '../store.js';
import { bytes, duration } from '../format.js';
import { api } from '../api.js';
import { isHealthy } from './sites.js';

const SKIP_KEY = 'cr-home-checklist-hidden';
const hidden = () => { try { return localStorage.getItem(SKIP_KEY) === '1'; } catch (e) { return false; } };
const hide = () => { try { localStorage.setItem(SKIP_KEY, '1'); } catch (e) { /* storage blocked: it comes back next time */ } };

const TONE = { bad: 'text-bad', warn: 'text-warn', info: 'text-brand' };

function Row({ tone = 'warn', title, detail, href, action }) {
  return h('a', { href, class: 'flex items-center gap-3 rounded-lg px-3 py-2.5 hover:bg-sunken' },
    h('span', { class: TONE[tone] || TONE.warn }, icon(tone === 'info' ? 'info' : 'alert', 'h-4 w-4')),
    h('span', { class: 'min-w-0 flex-1' }, h('span', { class: 'block truncate text-sm font-medium' }, title), detail ? h('span', { class: 'block truncate text-xs text-muted' }, detail) : null),
    action ? h('span', { class: 'shrink-0 text-xs font-medium text-brand' }, action) : null, icon('chevron', 'h-3.5 w-3.5 shrink-0 text-subtle'));
}

export function HomePage() {
  const role = store.session.me.role;
  const admin = role !== 'viewer';
  const stats = h('div', { class: 'grid gap-4 sm:grid-cols-2 lg:grid-cols-4' });
  const attention = h('div', {});
  const setup = h('div', {});
  const recent = h('div', {});
  let care = null;           // null = not loaded, false = not allowed / failed
  let backups = null;
  let activity = null;

  function attentionItems() {
    const st = store.status;
    const items = [];
    st.sites.filter((s) => !isHealthy(s)).forEach((s) => items.push({ tone: 'bad', title: `${s.name} is not healthy`,
      detail: s.has_service && s.service !== 'active' ? `Its service is ${s.service || 'stopped'}` : `${s.hostname} answers with ${s.public == null ? 'nothing' : s.public}`, href: `#/sites/${encodeURIComponent(s.name)}`, action: 'Open' }));
    const v = st.server;
    if (v.disk_total && (v.disk_total - v.disk_free) / v.disk_total > 0.85) items.push({ tone: 'warn', title: 'The disk is almost full', detail: `${bytes(v.disk_total - v.disk_free)} of ${bytes(v.disk_total)} used`, href: '#/maintenance', action: 'Clean up' });
    if (care) (care.findings || []).filter((f) => f.status !== 'ok').slice(0, 5).forEach((f) => items.push({ tone: f.status === 'bad' ? 'bad' : 'warn', title: f.title, detail: f.detail, href: '#/care', action: f.fix && !f.fix.blocked ? 'Fix' : 'Details' }));
    return items;
  }

  function checklist() {
    const s = store.session, st = store.status;
    const steps = [
      { done: st.sites.length > 0, title: 'Deploy your first site', detail: 'Upload a folder, pick a Git repository or start from an empty site.', href: '#/deploy' },
      { done: !!s.cloudflare || (s.dnsProviders || []).length > 0, title: 'Connect a domain', detail: 'Cloudflare or another DNS provider, so sites get an address and HTTPS.', href: '#/integrations' },
      { done: backups ? !!backups.enabled : null, title: 'Turn on nightly backups', detail: 'Databases are backed up every night and old copies are pruned.', href: '#/databases' },
    ];
    if (s.auth === 'login') steps.push({ done: !!s.me.totp, title: 'Protect your account with two-factor', detail: 'A code from your phone on top of the password.', href: '#/settings?tab=account' });
    return steps;
  }

  function drawSetup() {
    if (!admin || hidden() || !store.status) { fill(setup); return; }
    const steps = checklist();
    if (steps.every((x) => x.done !== false)) { fill(setup); return; }          // nothing left to do (or still unknown): stay out of the way
    const left = steps.filter((x) => x.done === false).length;
    fill(setup, Card({ title: 'Finish setting up', subtitle: `${left} step${left === 1 ? '' : 's'} left`, actions: Button({ label: 'Hide', size: 'sm', variant: 'ghost', onClick: () => { hide(); drawSetup(); } }) },
      h('ul', { class: 'space-y-1' }, steps.map((x) => h('li', {}, h('a', { href: x.href, class: 'flex items-start gap-3 rounded-lg px-2 py-2 hover:bg-sunken' },
        h('span', { class: x.done ? 'mt-0.5 text-ok' : 'mt-0.5 text-subtle' }, icon(x.done ? 'check' : 'info', 'h-4 w-4')),
        h('span', { class: 'min-w-0' }, h('span', { class: 'block text-sm font-medium' + (x.done ? ' text-muted line-through' : '') }, x.title), x.done ? null : h('span', { class: 'block text-xs text-muted' }, x.detail)))))) ));
  }

  function draw() {
    const st = store.status;
    if (!st) {
      fill(stats, ...[0, 1, 2, 3].map(() => h('div', { class: 'card p-4' }, Skeleton(2))));
      fill(attention, store.error ? Alert({ tone: 'bad', title: 'Could not read the server' }, store.error, h('div', { class: 'mt-3' }, Button({ label: 'Try again', icon: 'refresh', size: 'sm', onClick: () => refresh() }))) : Card({ title: 'Needs attention' }, Skeleton(3)));
      return;
    }
    const v = st.server;
    const healthy = st.sites.filter(isHealthy).length;
    const used = v.disk_total ? v.disk_total - v.disk_free : 0;
    fill(stats,
      Stat({ label: 'Sites', value: st.sites.length, hint: st.sites.length - healthy ? `${st.sites.length - healthy} need attention` : 'all healthy', icon: 'sites', href: '#/sites' }),
      Stat({ label: 'Memory', value: bytes(v.ram_total - v.ram_avail), hint: `of ${bytes(v.ram_total)}`, icon: 'cpu', meter: { value: v.ram_total - v.ram_avail, max: v.ram_total }, href: admin ? '#/metrics' : null }),
      Stat({ label: 'Disk', value: bytes(used), hint: `of ${bytes(v.disk_total)}`, icon: 'database', meter: { value: used, max: v.disk_total }, href: admin ? '#/maintenance' : null }),
      Stat({ label: 'Uptime', value: duration(v.uptime), hint: `load ${v.load.join(' ')}`, icon: 'clock', href: admin ? '#/server' : null }));
    const items = attentionItems();
    fill(attention, Card({ title: 'Needs attention', subtitle: items.length ? `${items.length} thing${items.length === 1 ? '' : 's'} to look at` : null, bodyClass: 'p-2' },
      items.length ? h('div', {}, items.map(Row)) : EmptyState({ icon: 'check', title: 'Everything looks good', body: care === null && admin ? 'Checking the server...' : 'Sites are up and the server is healthy.' })));
    drawSetup();
  }

  function drawRecent() {
    if (!activity) { fill(recent); return; }
    fill(recent, Card({ title: 'Recent activity', actions: Button({ label: 'See all', size: 'sm', variant: 'ghost', href: '#/activity' }), bodyClass: 'p-2' },
      activity.length ? h('ul', {}, activity.map((e) => h('li', { class: 'flex items-center gap-3 px-3 py-2 text-sm' },
        Badge(e.kind, e.ok === false ? 'bad' : 'neutral'), h('span', { class: 'min-w-0 flex-1 truncate' }, e.target || e.detail || ''), h('span', { class: 'shrink-0 text-xs text-muted' }, e.who || '')))) : h('p', { class: 'px-3 py-2 text-sm text-muted' }, 'Nothing yet.')));
  }

  const actions = admin ? [Button({ label: 'Deploy a site', icon: 'rocket', variant: 'primary', href: '#/deploy' })] : [];
  const quick = admin ? Card({ title: 'Quick actions', bodyClass: 'card-body grid gap-2 sm:grid-cols-2' },
    ...[['Deploy a site', 'rocket', '#/deploy'], ['Add a database', 'database', '#/databases'], ['Install an app', 'box', '#/apps'], ['Check server care', 'shield', '#/care'], ['Open files', 'folder', '#/files'], ['Read the manual', 'book', '#/manual']]
      .map(([label, ic, href]) => h('a', { href, class: 'flex items-center gap-3 rounded-lg border border-line px-3 py-2.5 text-sm font-medium hover:bg-sunken' }, icon(ic, 'h-4 w-4 text-brand'), label))) : null;

  const unsub = subscribe(draw);
  if (!store.status) refresh();
  draw();
  if (admin) {
    api('/api/care').then((r) => { care = r; draw(); }).catch(() => { care = false; draw(); });
    api('/api/backups/schedule').then((r) => { backups = r; drawSetup(); }).catch(() => { backups = null; });
  }
  api('/api/activity').then((r) => { activity = (r.events || []).slice(0, 6); drawRecent(); }).catch(() => {});

  const el = h('div', { class: 'space-y-6' },
    PageHeader({ title: 'Home', description: store.session.server.mode === 'local' ? 'This server' : store.session.server.host, actions }),
    stats, attention, setup, h('div', { class: 'grid gap-6 lg:grid-cols-2' }, quick, recent));
  return { el, destroy: unsub };
}
