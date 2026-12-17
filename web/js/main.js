// App shell: sidebar navigation, routing, theme toggle, polling.
import { h, icon, toast, Alert, Meter, Tabs } from './kit.js';
import { api } from './api.js';
import { route, start } from './router.js';
import { store, subscribe, loadSession, refresh, startPolling } from './store.js';
import { setTheme } from './util.js';
import { mountDeployDock } from './deploydock.js';
import { HomePage } from './pages/home.js';
import { SitesPage } from './pages/sites.js';
import { SitePage } from './pages/site.js';
import { DeployPage } from './pages/deploy.js';
import { DatabasesPage } from './pages/databases.js';
import { DomainsPage } from './pages/domains.js';
import { DnsPage } from './pages/dns.js';
import { ServerPage } from './pages/server.js';
import { ActivityPage } from './pages/activity.js';
import { SettingsPage, TwoFactorGate } from './pages/settings.js';
import { ManualPage } from './pages/manual.js';
import { AuthPage } from './pages/auth.js';
import { UsersPage } from './pages/users.js';
import { MaintenancePage } from './pages/maintenance.js';
import { ProtectPage } from './pages/protect.js';
import { FleetPage } from './pages/fleet.js';
import { FilesPage } from './pages/files.js';
import { TerminalPage } from './pages/terminal.js';
import { MailPage } from './pages/mail.js';
import { MigratePage } from './pages/migrate.js';
import { AppsPage } from './pages/apps.js';
import { CarePage } from './pages/care.js';
import { MetricsPage } from './pages/metrics.js';
import { MigrationRunPage } from './pages/migration-run.js';

const RANK = { viewer: 1, admin: 2, super_admin: 3 };
const can = (role) => RANK[store.session.me.role] >= RANK[role];
// The sidebar lists only the few areas you live in. Related pages are tabs INSIDE the area (the bar above the page), not more sidebar rows.
// Every old URL (#/metrics, #/care, #/dns ...) still works: a page belongs to a section and the tab bar simply follows it.
const admin = () => can('admin');
const superAdmin = () => can('super_admin');
const SECTIONS = [
  { id: 'home', label: 'Home', icon: 'home', tabs: [{ path: '/home', label: 'Home' }] },
  { id: 'sites', label: 'Sites', icon: 'sites', tabs: [
    { path: '/sites', label: 'Sites' }, { path: '/deploy', label: 'Deploy', show: admin }, { path: '/migrate', label: 'Migrate', show: admin }] },
  { id: 'databases', label: 'Databases', icon: 'database', tabs: [{ path: '/databases', label: 'Databases', show: admin }] },
  { id: 'apps', label: 'Apps', icon: 'box', tabs: [{ path: '/apps', label: 'Apps', show: admin }] },
  { id: 'server', label: 'Server', icon: 'server', tabs: [
    { path: '/server', label: 'Overview', show: admin }, { path: '/metrics', label: 'Metrics', show: admin }, { path: '/care', label: 'Server care', show: admin },
    { path: '/maintenance', label: 'Maintenance', show: admin }, { path: '/files', label: 'Files', show: admin }, { path: '/terminal', label: 'Terminal', show: superAdmin },
    { path: '/protect', label: 'Firewall & email', show: admin }, { path: '/fleet', label: 'All servers', show: superAdmin }] },
  { id: 'domains', label: 'Domains', icon: 'globe', tabs: [
    { path: '/domains', label: 'Domains', show: admin }, { path: '/dns', label: 'DNS hosting', show: superAdmin }, { path: '/mail', label: 'Mail', show: admin }] },
  { id: 'activity', label: 'Activity', icon: 'activity', tabs: [{ path: '/activity', label: 'Activity' }] },
  { id: 'settings', label: 'Settings', icon: 'settings', footer: true, tabs: [
    { path: '/settings', label: 'Settings' }, { path: '/integrations', label: 'Integrations', show: superAdmin },
    { path: '/users', label: 'Users', show: () => store.session.auth === 'login' && can('super_admin') }] },
  { id: 'manual', label: 'Manual', icon: 'book', footer: true, tabs: [{ path: '/manual', label: 'Manual' }] },
];
const visibleTabs = (sec) => sec.tabs.filter((t) => !t.show || t.show());
const underPath = (path, p) => path === p || path.startsWith(p + '/');
const sectionOf = (path) => SECTIONS.find((sec) => sec.tabs.some((t) => underPath(path, t.path)));

function Brand() {
  return h('a', { href: '#/home', class: 'flex items-center gap-2.5 px-2' },
    h('span', { class: 'flex h-8 w-8 items-center justify-center rounded-lg bg-brand text-brand-ink' }, icon('terminal', 'h-4 w-4')),
    h('span', { class: 'text-base font-semibold tracking-tight' }, 'Shiplane'));
}

// Progress indicator for a running migration: visible on every page, links to the live view. Stays after it ends until dismissed.
const seen = (id) => { try { return sessionStorage.getItem('dismissed-run') === id; } catch (e) { return false; } };
const markSeen = (id) => { try { sessionStorage.setItem('dismissed-run', id); } catch (e) { /* private mode: it simply reappears */ } };

function MigrationDock({ compact = false } = {}) {
  const el = h('a', { class: compact ? 'hidden items-center gap-2 text-xs' : 'mx-3 mb-3 hidden rounded-lg border border-line p-3 text-left', href: '#/migrate' });
  let last = null;
  el.paint = (run) => {
    const show = run && (run.status === 'running' || !seen(run.id));
    el.classList.toggle('hidden', !show);
    el.classList.toggle('flex', !!show && compact);
    el.classList.toggle('block', !!show && !compact);
    if (!show) return;
    el.href = `#/migrate/run/${run.id}`;
    const running = run.status === 'running';
    const tone = running ? 'text-brand animate-spin' : run.status === 'done' ? 'text-ok' : 'text-bad';
    const label = running ? 'Migrating...' : run.status === 'done' ? 'Migration finished' : 'Migration needs attention';
    const head = h('span', { class: 'flex items-center gap-2 text-xs font-medium' }, h('span', { class: tone }, icon(running ? 'loader' : run.status === 'done' ? 'check' : 'alert', 'h-4 w-4')), label);
    if (compact) { el.replaceChildren(head); return; }
    el.replaceChildren(head, h('span', { class: 'mt-1 block truncate text-xs text-muted' }, running ? (run.step || 'Starting...') : run.title),
      running ? h('span', { class: 'mt-2 block' }, Meter({ value: run.done, max: run.total || 1, warnAt: 101, badAt: 101 })) : h('span', { class: 'mt-1 block text-xs text-brand' }, 'View details'));
  };
  el.addEventListener('click', () => { if (last && last.status !== 'running') { markSeen(last.id); el.classList.add('hidden'); } });
  el.track = (run) => { last = run; };
  return el;
}

function startMigrationWatch(docks) {
  let prev = null;
  const tick = async () => {
    try {
      const { run } = await api('/api/migrate/active');
      if (prev && prev.id === run?.id && prev.status === 'running' && run.status !== 'running') {
        toast(run.status === 'done' ? 'Migration finished' : 'Migration finished with problems', { tone: run.status === 'done' ? 'ok' : 'warn', title: run.title, timeout: 10000 });
      }
      prev = run;
      docks.forEach((d) => { d.track(run); d.paint(run); });
    } catch (e) { /* the app may be restarting: try again on the next tick */ }
  };
  const loop = async () => {
    if (!document.hidden) await tick();
    setTimeout(loop, prev && prev.status === 'running' ? 3000 : 30000);   // quick while a migration runs, relaxed otherwise, silent in a hidden tab
  };
  loop();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
}

function buildShell() {
  const links = [];
  const navLink = (sec, cls, labelled) => {
    const tabs = visibleTabs(sec);
    if (!tabs.length) return null;
    const a = h('a', { href: '#' + tabs[0].path, class: cls, 'data-section': sec.id, title: labelled ? null : sec.label, 'aria-label': sec.label }, icon(sec.icon, 'h-4 w-4'), labelled ? sec.label : null);
    links.push(a);
    return a;
  };
  const nav = h('nav', { class: 'flex-1 space-y-0.5 overflow-y-auto px-3 py-4', 'aria-label': 'Main' }, SECTIONS.filter((sec) => !sec.footer).map((sec) => navLink(sec, 'nav-link', true)));
  const pinned = h('div', { class: 'flex items-center gap-1' }, SECTIONS.filter((sec) => sec.footer).map((sec) => navLink(sec, 'btn btn-ghost btn-icon btn-sm', false)));
  const sectionBar = h('div', { class: 'mx-auto hidden w-full max-w-6xl px-4 pt-5 sm:px-8 sm:pt-6' });
  const dot = h('span', { class: 'h-2 w-2 rounded-full bg-subtle' });
  const conn = h('div', { class: 'min-w-0' }, h('p', { class: 'truncate text-xs font-medium' }), h('p', { class: 'text-xs text-muted' }));
  const themeBtn = h('button', { class: 'btn btn-ghost btn-icon btn-sm', 'aria-label': 'Toggle theme', title: 'Toggle light/dark', onClick: () => { const dark = !document.documentElement.classList.contains('dark'); setTheme(dark ? 'dark' : 'light'); paintTheme(); } });
  const paintTheme = () => themeBtn.replaceChildren(icon(document.documentElement.classList.contains('dark') ? 'sun' : 'moon', 'h-4 w-4'));
  paintTheme();
  const loginMode = store.session.auth === 'login';
  const signOut = h('button', { class: 'btn btn-ghost btn-icon btn-sm', 'aria-label': 'Sign out', title: 'Sign out', onClick: async () => { await api('/api/auth/logout', {}).catch(() => {}); location.reload(); } }, icon('power', 'h-4 w-4'));
  const account = loginMode ? h('div', { class: 'flex items-center justify-between gap-2 border-t border-line px-3 py-2.5' },
    h('div', { class: 'min-w-0' }, h('p', { class: 'truncate text-xs font-medium' }, store.session.me.email), h('p', { class: 'text-xs capitalize text-muted' }, store.session.me.role.replace('_', ' '))), signOut) : null;
  const dock = MigrationDock();
  // Super admins with more than one server pick which one these pages manage (their own choice; others are not affected).
  function ServerPicker() {
    const box = h('div', { class: 'hidden border-b border-line px-3 py-2' });
    if (!can('super_admin')) return box;
    api('/api/fleet').then((f) => {
      if (f.servers.length < 2) return;
      const sel = h('select', { class: 'input w-full text-sm', 'aria-label': 'Server to manage', onChange: async () => {
        try { await api('/api/fleet/select', { id: sel.value }); location.reload(); } catch (e) { toast(e.message, { tone: 'bad' }); sel.value = f.selected; }
      } }, ...f.servers.map((s) => h('option', { value: s.id }, s.name + (s.active ? ' (default)' : ''))));
      sel.value = f.selected;
      box.append(h('label', { class: 'mb-1 block text-xs text-muted' }, 'Server'), sel);
      box.classList.remove('hidden');
    }).catch(() => {});
    return box;
  }
  const topDock = MigrationDock({ compact: true });
  const side = h('aside', { id: 'sidebar', class: 'fixed inset-y-0 left-0 z-40 hidden w-64 flex-col border-r border-line bg-surface lg:flex' },
    h('div', { class: 'flex h-14 items-center border-b border-line px-3' }, Brand()), ServerPicker(), nav, dock, account,
    h('div', { class: 'flex items-center justify-between gap-2 border-t border-line p-3' },
      h('div', { class: 'flex min-w-0 items-center gap-2.5' }, dot, conn), h('div', { class: 'flex items-center gap-0.5' }, pinned, themeBtn)));
  const backdrop = h('div', { class: 'fixed inset-0 z-30 hidden bg-black/40 lg:hidden', onClick: () => toggleNav(false) });
  const toggleNav = (open) => { side.classList.toggle('hidden', !open); side.classList.toggle('flex', open || window.innerWidth >= 1024); backdrop.classList.toggle('hidden', !open); };
  const top = h('header', { class: 'sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-surface/90 px-4 backdrop-blur lg:hidden' },
    h('button', { class: 'btn btn-ghost btn-icon btn-sm', 'aria-label': 'Open menu', onClick: () => toggleNav(true) }, icon('menu', 'h-5 w-5')), Brand(), h('span', { class: 'ml-auto' }, topDock));
  const outlet = h('main', { class: 'mx-auto w-full max-w-6xl px-4 py-6 sm:px-8 sm:py-8', id: 'main' });
  const el = h('div', {}, backdrop, side, h('div', { class: 'lg:pl-64' }, top, sectionBar, outlet));

  const paintConn = () => {
    const s = store.session.server;
    conn.children[0].textContent = s.mode === 'local' ? 'This server' : `${s.user}@${s.host}`;
    conn.children[1].textContent = store.error ? 'Not reachable' : store.status ? (s.mode === 'local' ? 'Running locally' : 'Connected over SSH') : 'Connecting...';
    dot.className = 'h-2 w-2 rounded-full ' + (store.error ? 'bg-bad' : store.status ? 'bg-ok' : 'bg-subtle');
  };
  subscribe(paintConn);
  paintConn();

  return { el, outlet, docks: [dock, topDock], mark(path) {
    const sec = sectionOf(path);
    links.forEach((a) => { if (sec && a.dataset.section === sec.id) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    const tabs = sec ? visibleTabs(sec) : [];
    const exact = tabs.find((t) => t.path === path);                 // the bar shows on the section's own pages, not on a site's detail page or a running migration
    if (tabs.length > 1 && exact) { sectionBar.replaceChildren(Tabs({ tabs: tabs.map((t) => ({ id: t.path, label: t.label })), active: exact.path, onChange: (p) => { location.hash = '#' + p; } })); sectionBar.classList.remove('hidden'); } else sectionBar.classList.add('hidden');
    toggleNav(false);
    document.title = `${({ home: 'Home', sites: 'Sites', deploy: 'Deploy', databases: 'Databases', server: 'Server', metrics: 'Metrics', care: 'Server care', apps: 'Apps', maintenance: 'Maintenance', protect: 'Firewall & email', fleet: 'All servers', files: 'Files', terminal: 'Terminal', mail: 'Mail', migrate: 'Migrate', domains: 'Domains', integrations: 'Integrations', dns: 'DNS hosting', activity: 'Activity', users: 'Users', manual: 'Manual', settings: 'Settings' })[path.split('/')[1]] || 'Shiplane'} - Shiplane`;
  } };
}

async function boot() {
  const app = document.getElementById('app');
  window.addEventListener('auth-required', () => location.reload());
  let who;
  try { who = await api('/api/auth/me'); } catch (e) {
    app.replaceChildren(h('div', { class: 'mx-auto max-w-lg p-8' }, Alert({ tone: 'bad', title: 'Could not start' }, e.message)));
    return;
  }
  if (!who.authenticated) {
    if (who.auth === 'login') { app.replaceChildren(AuthPage({ onDone: () => location.reload() })); return; }
    app.replaceChildren(h('div', { class: 'mx-auto max-w-lg p-8' }, Alert({ tone: 'warn', title: 'Open the link from the terminal' }, 'The app needs the access link printed in the terminal window where you started it.')));
    return;
  }
  try { await loadSession(); } catch (e) {
    app.replaceChildren(h('div', { class: 'mx-auto max-w-lg p-8' }, Alert({ tone: 'bad', title: 'Could not start' }, e.message)));
    return;
  }
  if (store.session.auth === 'login' && store.session.require2fa && !store.session.me.totp) { app.replaceChildren(TwoFactorGate()); return; }
  const shell = buildShell();
  app.replaceChildren(shell.el);
  window.addEventListener('keydown', (e) => {
    if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { const s = document.querySelector('[data-search]'); if (s) { e.preventDefault(); s.focus(); } }
  });
  route('/home', HomePage);
  route('/sites', SitesPage);
  route('/sites/:name', SitePage);
  route('/deploy', DeployPage);
  route('/databases', DatabasesPage);
  route('/domains', DomainsPage);
  route('/cloudflare', () => { location.replace('#/domains?tab=cloudflare'); return DomainsPage(); });
  route('/integrations', () => SettingsPage({ view: 'integrations' }));
  route('/dns', DnsPage);
  route('/server', ServerPage);
  route('/metrics', MetricsPage);
  route('/care', CarePage);
  route('/apps', AppsPage);
  route('/maintenance', MaintenancePage);
  route('/protect', ProtectPage);
  route('/fleet', FleetPage);
  route('/files', FilesPage);
  route('/terminal', TerminalPage);
  route('/mail', MailPage);
  route('/migrate', MigratePage);
  route('/migrate/run/:id', MigrationRunPage);
  route('/activity', ActivityPage);
  route('/users', UsersPage);
  route('/manual', ManualPage);
  route('/settings', SettingsPage);
  start(shell.outlet, ({ path }) => shell.mark(path));
  refresh();
  startPolling(((store.session.perf && store.session.perf.ui_poll) || 20) * 1000);
  startMigrationWatch(shell.docks);
  mountDeployDock();           // brings back deploys that were running before a refresh
}

boot();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});   // makes the app installable (it caches nothing)
