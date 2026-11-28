/* SquadSync web UI — vanilla JS, no build step.
   The same files run in a desktop browser and inside the Android WebView.
   Layout of this file: helpers → API → shell → one render function per screen → actions. */
'use strict';

// ---------- helpers ---------------------------------------------------------
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const view = $('#view');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const toHHMM = (min) => `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
const fromHHMM = (text) => { const [h, m] = String(text).split(':').map(Number); return h * 60 + (m || 0); };
const list = (text) => String(text || '').split(',').map((s) => s.trim()).filter(Boolean);
const hours = (min) => { const h = Math.round(min / 6) / 10; return `${h} hour${h === 1 ? '' : 's'}`; };
const when = (iso) => iso ? new Date(iso).toLocaleString('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) + ' IST' : '';
const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { value == null ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch { /* private mode */ } },
};

// Present only inside the Android shell. The web UI works without it.
// Bridge methods (see android/.../NativeBridge.kt): getToken, getTheme, setTheme, openProfile,
// startVoice, confirmBiometric, onLogout, requireLogin, scanQr, saveOffline, notifyInbox, pushStatus.
const native = window.SquadSyncNative || null;
// In the app the session lives in the phone's encrypted storage and is handed over after unlock;
// in a browser it lives in localStorage.
const state = { token: native ? (native.getToken() || null) : store.get('ss_token'),
                user: null, meta: null, assist: {}, timers: [] };
if (native) document.documentElement.classList.add('in-app');

// Offline cache (Android only): hand the shell a copy of what was just loaded, so it can show it
// after an offline restart. kinds: profile, project, dashboard, pass.
const cacheOffline = (kind, data) => { if (native && native.saveOffline) native.saveOffline(kind, JSON.stringify(data)); };

// Things that still make sense with no connection. Everything else needs the server to confirm.
const WORKS_OFFLINE = new Set(['theme', 'jump', 'invBox', 'useExample', 'addRole', 'removeRow', 'addSlot',
                               'toggleRegister', 'fillDemo', 'reload', 'openProfile', 'logout']);
function showConnection() {
  const offline = !navigator.onLine;
  document.documentElement.classList.toggle('offline', offline);
  const banner = $('#offline-banner');
  if (banner) banner.hidden = !offline;
}
window.addEventListener('offline', showConnection);
window.addEventListener('online', () => { showConnection(); if (state.token) { connectLive(); router({ keepScroll: true }); } });

function toast(text) {
  const el = $('#toast');
  el.textContent = text; el.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { el.hidden = true; }, 3500);
}

function confirmDialog(title, bodyHtml, yesLabel) {
  const dlg = $('#confirm');
  $('#confirm-title').textContent = title;
  $('#confirm-body').innerHTML = bodyHtml;
  $('#confirm-yes').textContent = yesLabel;
  return new Promise((resolve) => {
    dlg.addEventListener('close', () => resolve(dlg.returnValue === 'yes'), { once: true });
    dlg.returnValue = 'no';
    dlg.showModal();
  });
}

// ---------- API ---------------------------------------------------------------
async function api(path, { method = 'GET', body, headers = {} } = {}) {
  let res;
  // Give up on a request that gets no answer, so one dead connection cannot hold up every later screen.
  const giveUp = new AbortController();
  const timer = setTimeout(() => giveUp.abort(), path.startsWith('/assistant') ? 90000 : 20000);
  try {
    res = await fetch('/api' + path, {
      signal: giveUp.signal,
      method,
      headers: { ...(body ? { 'Content-Type': 'application/json' } : {}),
                 ...(state.token ? { Authorization: 'Bearer ' + state.token } : {}), ...headers },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    const err = new Error("Can't reach the server. Check your connection and try again.");
    err.offline = true;                      // the request never got an answer
    throw err;
  } finally { clearTimeout(timer); }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    const detail = data && data.detail;
    const message = typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map((d) => d.msg).join('; ')
      : (detail && detail.message) || `Request failed (${res.status})`;
    const err = new Error(message);
    err.status = res.status; err.detail = detail;
    if (res.status === 401 && state.token && !path.startsWith('/auth/')) {
      signOutLocal();
      if (native) native.requireLogin(); else location.hash = '#/login';
    }
    throw err;
  }
  return data;
}

function signOutLocal() {
  state.token = null; state.user = null; state.assist = {}; state.lastNoteId = null;
  if (liveSync.socket) liveSync.socket.close();
  store.set('ss_token', null);
  try { sessionStorage.clear(); } catch { /* ignore */ }
}

// ---------- shell: theme, nav, router --------------------------------------------
function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme; else delete document.documentElement.dataset.theme;
}
// In the app the native theme setting is the single source of truth.
applyTheme(native ? native.getTheme() : store.get('ss_theme'));

// [pattern, render function, nav tab, live]. live = safe to redraw when another client changes something
// (screens that only show data; forms the user is typing in are never redrawn underneath them).
const routes = [
  [/^#\/login$/, renderLogin, null, false],
  [/^#\/feed$/, renderFeed, 'feed', true],
  [/^#\/new$/, () => renderProjectForm(null), 'feed', false],
  [/^#\/project\/(\d+)$/, renderProject, 'feed', true],
  [/^#\/project\/(\d+)\/edit$/, renderProjectForm, 'feed', false],
  [/^#\/project\/(\d+)\/dashboard$/, renderDashboard, 'feed', true],
  [/^#\/project\/(\d+)\/assistant$/, renderAssistant, 'feed', false],
  [/^#\/invitations$/, renderInvitations, 'invitations', true],
  [/^#\/invitation\/(\d+)$/, renderInvitation, 'invitations', true],
  [/^#\/inbox$/, renderInbox, 'inbox', true],
  [/^#\/profile$/, renderProfile, 'profile', false],
  [/^#\/join(?:\/(.+))?$/, renderJoin, 'feed', true],
];
const isLiveRoute = () => routes.some(([re, , , liveOk]) => liveOk && re.test(location.hash || '#/feed'));

// Screens load one at a time. If a new navigation arrives while one is loading (for example a tapped
// notification during start-up), it waits and then runs; an older load can never draw over a newer screen.
let routing = null;
let routeNext = null;
function router(options) {
  if (routing) { routeNext = options || {}; return routing; }
  routing = (async () => {
    try {
      await showRoute(options);
      while (routeNext) { const next = routeNext; routeNext = null; await showRoute(next); }
    } finally { routing = null; }
  })();
  return routing;
}

async function showRoute(options) {
  const keepScroll = Boolean(options && options.keepScroll);
  const scrollY = window.scrollY;
  // Show the loading bar only if this takes a moment; a flash for an instant load is just noise.
  const slow = setTimeout(() => { $('#progress').hidden = false; }, 180);
  try { await drawRoute(keepScroll, scrollY); }
  finally { clearTimeout(slow); $('#progress').hidden = true; }
}

// Plays the "screen arrives" animation on an element, once. Live refreshes do not call this,
// so a dashboard that redraws every few seconds never flickers.
function playEnter(el) {
  if (!el) return;
  el.classList.remove('enter');
  void el.offsetWidth;                       // restart the animation if it was already running
  el.classList.add('enter');
  clearTimeout(el.enterTimer);
  el.enterTimer = setTimeout(() => el.classList.remove('enter'), 900);
}

async function drawRoute(keepScroll, scrollY) {
  state.timers.forEach(clearInterval); state.timers = [];
  showConnection();
  const hash = location.hash || '#/feed';
  try {
    if (!state.meta) state.meta = await api('/meta');
    if (state.token && !state.user) { state.user = await api('/me'); cacheOffline('profile', state.user); }
  } catch (err) {
    if (!err.offline) signOutLocal();        // the server answered: the session is not valid
    else {                                   // no answer at all: the network or the server is down, not a sign-out
      view.innerHTML = `<div class="card warn"><h2>Can't reach the server</h2>
        <p class="muted">Check your connection, then try again.</p><button data-act="reload">Try again</button></div>`;
      return;
    }
  }
  if (state.token) connectLive();
  if (!state.token && native) state.token = native.getToken() || null;
  if (!state.token && native) { native.requireLogin(); return; }      // sign-in is a native screen in the app
  if (!state.token && hash !== '#/login') { store.set('ss_after_login', hash); location.hash = '#/login'; return; }
  if (state.token && hash === '#/login') { location.hash = '#/feed'; return; }

  const match = routes.map(([re, fn, nav]) => [hash.match(re), fn, nav]).find(([m]) => m);
  if (!match) { location.hash = '#/feed'; return; }
  const [m, fn, nav] = match;
  $('#topbar').hidden = !state.token;
  $$('#nav a').forEach((a) => a.classList.toggle('active', a.dataset.nav === nav));
  try {
    await fn(...m.slice(1).map((x) => (x === undefined ? x : decodeURIComponent(x))));
  } catch (err) {
    state.lastError = `${err.name}: ${err.message}\n${err.stack || ''}`;     // for debugging from DevTools
    view.innerHTML = !err.offline
      ? `<div class="card bad"><h2>Something went wrong</h2><p>${esc(err.message)}</p>
          <a class="btn" href="#/feed">Back to projects</a></div>`
      : `<div class="card warn"><h2>This screen needs a connection</h2>
          <p class="muted">The server can't be reached right now. It loads by itself when you are back online.</p>
          <button data-act="reload">Try again</button></div>`;
  }
  window.scrollTo(0, keepScroll ? scrollY : 0);
  if (!keepScroll) playEnter(view);
  refreshUnread();
}
window.addEventListener('hashchange', () => router());

async function refreshUnread() {
  if (!state.token) return;
  try {
    const { unread, items } = await api('/notifications');
    const el = $('#unread');
    el.hidden = !unread; el.textContent = unread;
    // In the app, a new invitation that arrives while it is open also shows as a system notification.
    // It is labelled as an inbox update: it is not a remote push.
    const newest = items.length ? items[0].id : 0;
    if (state.lastNoteId != null && native && native.notifyInbox) {
      items.filter((n) => n.id > state.lastNoteId && !n.is_read && n.invitation_id)
        .forEach((n) => native.notifyInbox(n.title, n.body, String(n.invitation_id)));
    }
    state.lastNoteId = newest;
  } catch { /* offline or signed out: keep the last value */ }
}
setInterval(refreshUnread, 10000);   // polling fallback: works even when the live socket is down

// ---------- live sync --------------------------------------------------------------------
// A WebSocket that only ever says "something changed". We answer by re-fetching the current screen
// through the normal API, so the socket can drop or lag without the screen ever being wrong.
const liveSync = { socket: null, connected: false, retryMs: 1000, timer: null };
function connectLive() {
  if (!state.token || liveSync.socket) return;
  let socket;
  try { socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws'); }
  catch { return; }
  liveSync.socket = socket;
  socket.onopen = () => socket.send(JSON.stringify({ type: 'auth', token: state.token }));
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === 'ready') { liveSync.connected = true; liveSync.retryMs = 1000; showLiveState(); }
    if (message.type === 'changed') { clearTimeout(liveSync.timer); liveSync.timer = setTimeout(liveRefresh, 300); }
  };
  socket.onclose = () => {
    liveSync.socket = null; liveSync.connected = false; showLiveState();
    if (state.token) setTimeout(connectLive, liveSync.retryMs);
    liveSync.retryMs = Math.min(liveSync.retryMs * 2, 15000);
  };
}
function showLiveState() {
  const el = $('#live-state');
  if (!el) return;
  el.textContent = liveSync.connected ? 'Live updates on' : 'Refreshing every 8 seconds';
  el.className = 'pill ' + (liveSync.connected ? 'ok' : 'plain');
}
async function liveRefresh() {
  refreshUnread();
  if (!isLiveRoute() || document.hidden || $('dialog[open]')) return;
  // Leave the screen alone while the user is in the middle of something on it.
  const active = document.activeElement;
  const typing = active && view.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName);
  if (typing || $('#msg') || $('input[name="role_id"]:checked')) return;
  await router({ keepScroll: true });
}

// Click handling: any element with data-act="name" runs actions.name(element, event).
const actions = {};
document.addEventListener('click', async (event) => {
  const el = event.target.closest('[data-act]');
  if (!el || el.disabled) return;
  if (el.tagName !== 'INPUT') event.preventDefault();
  if (!navigator.onLine && !WORKS_OFFLINE.has(el.dataset.act)) { toast('You are offline. This needs the server.'); return; }
  // Buttons show a spinner while their action runs, unless it finishes at once.
  const busy = el.tagName === 'BUTTON' ? setTimeout(() => el.classList.add('busy'), 150) : null;
  try { await actions[el.dataset.act](el, event); } catch (err) { toast(err.message); }
  finally { clearTimeout(busy); el.classList.remove('busy'); }
});
document.addEventListener('submit', async (event) => {
  const form = event.target.closest('form[data-form]');
  if (!form) return;
  event.preventDefault();
  if (!navigator.onLine) { toast('You are offline. This needs the server.'); return; }
  const button = $('button[type="submit"], button:not([type])', form);
  if (button) button.disabled = true;
  const busy = button ? setTimeout(() => button.classList.add('busy'), 150) : null;
  try { await actions[form.dataset.form](form, event); } catch (err) { toast(err.message); }
  finally { clearTimeout(busy); if (button) { button.disabled = false; button.classList.remove('busy'); } }
});

actions.theme = () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === 'dark'
    : matchMedia('(prefers-color-scheme: dark)').matches;
  const next = dark ? 'light' : 'dark';
  store.set('ss_theme', next); applyTheme(next);
  if (native && native.setTheme) native.setTheme(next);
};
actions.logout = async () => {
  try { await api('/auth/logout', { method: 'POST' }); } catch { /* token already invalid */ }
  signOutLocal();
  if (native) native.onLogout(); else location.hash = '#/login';
};
// Profile: a native screen in the app, the web page in a browser. Both edit the same account.
actions.openProfile = () => { if (native) native.openProfile(); else location.hash = '#/profile'; };
window.onProfileChanged = () => { state.user = null; router(); };

// ---------- shared bits of markup ---------------------------------------------------
const modeBadge = () => {
  const a = state.meta.assistant;
  return `<span class="pill ${a.mode === 'live' ? 'ok' : 'warn'}" title="${esc(a.detail)}">${esc(a.label)}</span>`;
};
const skillPills = (skills) => (skills || []).map((s) => `<span class="pill plain">${esc(s)}</span>`).join(' ');
const statusPill = (status) => {
  const tone = { draft: 'warn', sent: '', accepted: 'ok', declined: 'bad', cancelled: 'plain', expired: 'plain' }[status];
  const text = { draft: 'Draft · not sent', sent: 'Sent · awaiting reply', accepted: 'Accepted', declined: 'Declined',
                 cancelled: 'Cancelled', expired: 'Expired · role filled' }[status] || status;
  return `<span class="pill ${tone}">${text}</span>`;
};
const dayOptions = (selected, withAny) => (withAny ? '<option value="">Any day</option>' : '') +
  state.meta.days.map((d, i) => `<option value="${i}" ${String(selected) === String(i) ? 'selected' : ''}>${d}</option>`).join('');

function projectCard(p, extra = '') {
  return `<a class="card link" href="#/project/${p.id}">
    <div class="row between"><h3>${esc(p.name)}</h3><span class="pill plain">${esc(p.category || 'Project')}</span></div>
    <p class="muted small">${esc(p.goal)}</p>
    <p class="small">Captain ${esc(p.captain_name)} · ${esc(p.window.label)} IST · team of ${p.team_size}</p>
    <div class="row">${p.open_roles.length
      ? p.open_roles.map((r) => `<span class="pill">Needs ${esc(r.name)}</span>`).join('')
      : '<span class="pill ok">Team complete</span>'}</div>${extra}</a>`;
}

// ---------- sign in ----------------------------------------------------------------
function renderLogin() {
  const demo = state.meta.demo;
  view.innerHTML = `<div class="auth">
    <h1 class="brand" style="font-size:1.8rem">Squad<span>Sync</span></h1>
    <p class="muted">Find teammates whose skills and hours actually fit.</p>
    <form class="card" data-form="login">
      <div class="field"><label for="email">Email</label><input id="email" name="email" type="email" autocomplete="username" required></div>
      <div class="field"><label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required minlength="6"></div>
      <div class="field" id="name-field" hidden><label for="name">Your name</label><input id="name" name="name" autocomplete="name"></div>
      <div class="row"><button class="primary" type="submit" id="auth-submit">Sign in</button>
        <button type="button" class="ghost" data-act="toggleRegister" id="auth-toggle">Create an account</button></div>
    </form>
    ${demo.enabled ? `<div class="card"><h3>Demo accounts</h3>
      <p class="muted small">Fictional students. Password for all: <b>${esc(demo.accounts[0].password)}</b>. Tap one to fill the form.</p>
      <ul class="plain">${demo.accounts.slice(0, 6).map((a) => `<li class="row between">
        <span><b>${esc(a.name)}</b><br><span class="muted small">${esc(a.note || a.email)}</span></span>
        <button class="small" data-act="fillDemo" data-email="${esc(a.email)}" data-password="${esc(a.password)}">Use</button></li>`).join('')}
      </ul>
      <div class="row between section"><span class="small muted">Assistant: ${modeBadge()}</span>
        <button class="small danger" data-act="resetDemo">Reset demo data</button></div></div>` : ''}
  </div>`;
}
actions.toggleRegister = () => {
  const field = $('#name-field');
  field.hidden = !field.hidden;
  $('#name').required = !field.hidden;
  $('#auth-submit').textContent = field.hidden ? 'Sign in' : 'Create account';
  $('#auth-toggle').textContent = field.hidden ? 'Create an account' : 'I already have an account';
};
actions.fillDemo = (el) => { $('#email').value = el.dataset.email; $('#password').value = el.dataset.password; $('#auth-submit').focus(); };
actions.resetDemo = async () => {
  const ok = await confirmDialog('Reset demo data?', '<p>Fictional accounts and projects go back to their starting state. Accounts and projects you created yourself are kept.</p>', 'Reset');
  if (!ok) return;
  await api('/demo/reset', { method: 'POST' });
  signOutLocal(); toast('Demo data reset'); router();
};
actions.login = async (form) => {
  const data = Object.fromEntries(new FormData(form));
  const registering = !$('#name-field').hidden;
  const out = await api(registering ? '/auth/register' : '/auth/login', { method: 'POST', body: data });
  state.token = out.token; state.user = out.user;
  store.set('ss_token', out.token);
  if (native && native.onLogin) native.onLogin(out.token);
  const next = registering ? '#/profile' : (store.get('ss_after_login') || '#/feed');
  store.set('ss_after_login', null);
  location.hash = next;
};

// ---------- project feed -------------------------------------------------------------
async function renderFeed() {
  const [recs, mine] = await Promise.all([api('/recommendations'), api('/projects?mine=true')]);
  // Offline "pass": the teams I am on, my role, the session, the roster and the join code.
  cacheOffline('pass', mine.map((p) => ({
    name: p.name, goal: p.goal, window: p.window.label, join_code: p.join_code, captain: p.captain_name,
    my_role: (p.roster.find((m) => m.user_id === state.user.id) || {}).role || '',
    roster: p.roster.map((m) => ({ name: m.name, role: m.role })),
    open_roles: p.open_roles.map((r) => r.name) })));
  const kept = state.feedFilters || {};
  view.innerHTML = `
    <div class="row between"><h1>Projects</h1>
      <div class="row"><a class="btn small" href="#/join">Join with code</a><a class="btn small primary" href="#/new">New project</a></div></div>
    ${mine.length ? `<div class="section"><h2>My teams</h2>${mine.map((p) => projectCard(p,
      `<div class="row section">${p.is_captain ? '<span class="pill ok">You are captain</span>' : '<span class="pill ok">Member</span>'}</div>`)).join('')}</div>` : ''}
    <div class="section"><h2>Recommended for you</h2>
      <p class="muted small">Open roles your profile qualifies for, at times you listed as available.</p>
      ${recs.length ? recs.map((r) => projectCard(r.project, `<div class="section small">
          <span class="pill ${r.fit === 'full' ? 'ok' : 'warn'}">${r.fit === 'full' ? 'You fit' : 'Partial fit'}: ${esc(r.role_name)}</span>
          <p class="muted" style="margin-top:6px">${esc(r.why)}</p></div>`)).join('')
        : '<div class="card empty">No open role fits your skills and hours yet. Add skills and availability in your <a href="#/profile">profile</a>.</div>'}
    </div>
    <div class="section"><h2>All projects</h2>
      <form class="card grid" data-form="filterFeed" id="filters">
        <div><label for="f-q">Search</label><input id="f-q" name="q" placeholder="Name, goal, captain" value="${esc(kept.q || '')}"></div>
        <div><label for="f-skill">Skill needed</label><input id="f-skill" name="skill" placeholder="e.g. React" value="${esc(kept.skill || '')}"></div>
        <div><label for="f-role">Open role</label><input id="f-role" name="role" placeholder="e.g. designer" value="${esc(kept.role || '')}"></div>
        <div><label for="f-day">Working day</label><select id="f-day" name="day">${dayOptions(kept.day ?? '', true)}</select></div>
        <div style="align-self:end"><button type="submit">Apply filters</button></div>
      </form>
      <div id="feed-list"></div>
    </div>`;
  await actions.filterFeed($('#filters'));
}
actions.filterFeed = async (form) => {
  state.feedFilters = Object.fromEntries(new FormData(form));     // survive a live redraw
  const params = new URLSearchParams([...new FormData(form)].filter(([, v]) => v !== ''));
  const projects = await api('/projects?' + params);
  $('#feed-list').innerHTML = projects.length ? projects.map((p) => projectCard(p)).join('')
    : '<div class="card empty">No project matches those filters.</div>';
};

// ---------- project page ----------------------------------------------------------------
async function renderProject(id) {
  const p = await api('/projects/' + id);
  cacheOffline('project', p);
  view.innerHTML = `<a class="back" href="#/feed">← Projects</a>
    <div class="card">
      <div class="row between"><h1>${esc(p.name)}</h1><span class="pill plain">${esc(p.category || 'Project')}</span></div>
      <p>${esc(p.goal)}</p>
      <p class="small"><b>Captain:</b> ${esc(p.captain_name)} · <b>Working hours:</b> ${esc(p.window.label)} IST</p>
      ${p.is_captain ? `<div class="row section">
        <a class="btn primary" href="#/project/${p.id}/assistant">Find teammates</a>
        <a class="btn" href="#/project/${p.id}/dashboard">Captain dashboard</a>
        <a class="btn" href="#/project/${p.id}/edit">Edit</a></div>` : ''}
    </div>
    <div class="card"><h2>Roster (${p.roster.length})</h2>
      <ul class="plain">${p.roster.map((m) => `<li class="row between"><span><b>${esc(m.name)}</b>
        ${m.is_captain ? '<span class="pill ok">Captain</span>' : ''}</span><span class="muted">${esc(m.role)}</span></li>`).join('')}</ul></div>
    <div class="card"><h2>Open roles (${p.open_roles.length})</h2>
      ${p.open_roles.length ? `<ul class="plain">${p.open_roles.map((r) => `<li><b>${esc(r.name)}</b>
        <div class="row" style="margin-top:4px"><span class="muted small">Requires</span> ${skillPills(r.required_skills) || '<span class="muted small">no specific skill</span>'}</div></li>`).join('')}</ul>`
        : '<p class="muted">Every role is filled.</p>'}</div>
    ${p.join_code ? `<div class="card"><h2>Team QR and join code</h2>
      <p class="muted small">A teammate scans this in the SquadSync app, or types the code. They see the team and its open roles,
        pick a role they qualify for, and confirm. ${p.open_roles.length ? '' : '<b>Every role is filled, so nobody can join right now.</b>'}</p>
      <div id="qr-box" class="qr" role="img" aria-label="QR code for team join code ${esc(p.join_code)}"></div>
      <p style="font-size:1.3rem;font-weight:800;letter-spacing:.04em;margin-top:8px">${esc(p.join_code)}</p>
      <p class="small muted" style="word-break:break-all">Link: ${esc(location.origin)}/#/join/${esc(p.join_code)}</p></div>`
      : (!p.is_member && p.open_roles.length ? `<div class="card"><h2>Want to join?</h2>
      <p class="muted small">Ask the captain for the team code, then enter it here.</p>
      <a class="btn" href="#/join">Join with code</a></div>` : '')}`;
  if (p.join_code) {
    // The SVG is generated by our own server from the join code (no user text in it).
    api(`/projects/${id}/qr`).then((qr) => { const box = $('#qr-box'); if (box) box.innerHTML = qr.svg; }).catch(() => {});
  }
}

// ---------- create / edit project -----------------------------------------------------
const roleRow = (r = {}) => `<div class="role-row" data-role-id="${r.id || ''}">
  <input name="role_name" aria-label="Role name" placeholder="Role, e.g. Frontend developer" value="${esc(r.name || '')}" ${r.filled_by ? 'disabled' : ''}>
  <input name="role_skills" aria-label="Required skills" placeholder="Required skills, comma separated" value="${esc((r.required_skills || []).join(', '))}" ${r.filled_by ? 'disabled' : ''}>
  ${r.filled_by ? `<span class="pill ok">${esc(r.member_name)}</span>` : '<button type="button" class="small ghost" data-act="removeRow" aria-label="Remove role">Remove</button>'}</div>`;

async function renderProjectForm(id) {
  const p = id ? await api('/projects/' + id) : null;
  if (p && !p.is_captain) throw new Error('Only the captain can edit this project');
  const w = p ? p.window : { day: 5, start: 840, end: 1080 };
  view.innerHTML = `<a class="back" href="${p ? '#/project/' + p.id : '#/feed'}">← Back</a>
    <h1>${p ? 'Edit project' : 'New project'}</h1>
    <form class="card" data-form="saveProject" data-id="${p ? p.id : ''}">
      <div class="field"><label for="p-name">Project name</label><input id="p-name" name="name" required maxlength="80" value="${esc(p ? p.name : '')}"></div>
      <div class="field"><label for="p-goal">Goal</label><input id="p-goal" name="goal" maxlength="300" value="${esc(p ? p.goal : '')}" placeholder="One sentence: what will you demo?"></div>
      <div class="field"><label for="p-cat">Category</label><input id="p-cat" name="category" maxlength="40" value="${esc(p ? p.category : '')}" placeholder="e.g. Fintech"></div>
      <h3>Working session (India Standard Time)</h3>
      <p class="muted small">Matching treats this window as required attendance.</p>
      <div class="grid field">
        <div><label for="p-day">Day</label><select id="p-day" name="day">${dayOptions(w.day)}</select></div>
        <div><label for="p-start">Starts</label><input id="p-start" name="start" type="time" required value="${toHHMM(w.start)}"></div>
        <div><label for="p-end">Ends</label><input id="p-end" name="end" type="time" required value="${toHHMM(w.end)}"></div>
      </div>
      ${p ? '' : `<h3>Your own role</h3><div class="role-row field">
        <input name="my_role" aria-label="Your role" placeholder="e.g. Backend developer" required>
        <input name="my_skills" aria-label="Your role's skills" placeholder="Skills, comma separated"><span></span></div>`}
      <h3>Roles on the team</h3>
      <p class="muted small">A role with nobody in it is an open role. Filled roles cannot be removed here.</p>
      <div id="role-rows">${(p ? p.roles.filter((r) => !(r.filled_by === p.captain_id)) : [{}]).map(roleRow).join('')}</div>
      <button type="button" class="small" data-act="addRole">Add a role</button>
      <div class="row end section"><button class="primary" type="submit">${p ? 'Save changes' : 'Create project'}</button></div>
    </form>`;
}
actions.addRole = () => $('#role-rows').insertAdjacentHTML('beforeend', roleRow());
actions.removeRow = (el) => el.closest('.role-row, .slot-row').remove();
actions.saveProject = async (form) => {
  const f = new FormData(form);
  const roles = $$('#role-rows .role-row').map((row) => ({
    id: Number(row.dataset.roleId) || null,
    name: $('[name="role_name"]', row).value.trim(),
    required_skills: list($('[name="role_skills"]', row).value),
  })).filter((r) => r.name);
  const body = {
    name: f.get('name'), goal: f.get('goal'), category: f.get('category'),
    window: { day: Number(f.get('day')), start: fromHHMM(f.get('start')), end: fromHHMM(f.get('end')) },
    roles,
  };
  if (!form.dataset.id) body.captain_role = { name: f.get('my_role'), required_skills: list(f.get('my_skills')) };
  const saved = form.dataset.id
    ? await api('/projects/' + form.dataset.id, { method: 'PUT', body })
    : await api('/projects', { method: 'POST', body });
  toast('Project saved');
  location.hash = '#/project/' + saved.id;
};

// ---------- captain dashboard -------------------------------------------------------------
async function renderDashboard(id) {
  const draw = async () => {
    const d = await api(`/projects/${id}/dashboard`);
    const p = d.project;
    cacheOffline('dashboard', d);
    const invRow = (i) => `<li class="row between"><span><b>${esc(i.to_name)}</b> · ${esc(i.role_name)}<br>
      ${statusPill(i.status)}</span><a class="btn small" href="#/invitation/${i.id}">${i.status === 'draft' ? 'Review' : 'Open'}</a></li>`;
    view.innerHTML = `<a class="back" href="#/project/${p.id}">← ${esc(p.name)}</a>
      <div class="row between"><h1>Captain dashboard</h1><button class="small" data-act="reload">Refresh</button></div>
      <p class="muted small">${esc(p.window.label)} IST · every number is a count of the records listed below it. Tap a number to jump there.
        <span id="live-state" class="pill plain"></span></p>
      <div class="grid">
        <button class="tile" data-act="jump" data-to="sec-roster"><b>${d.counts.team_size}</b><span>Team size</span></button>
        <button class="tile" data-act="jump" data-to="sec-filled"><b>${d.counts.filled_roles}</b><span>Filled roles</span></button>
        <button class="tile" data-act="jump" data-to="sec-open"><b>${d.counts.open_roles}</b><span>Open roles</span></button>
        <button class="tile" data-act="jump" data-to="sec-pending"><b>${d.counts.pending_invitations}</b><span>Pending invitations</span></button>
        <button class="tile" data-act="jump" data-to="sec-drafts"><b>${d.counts.drafts}</b><span>Drafts to review</span></button>
      </div>
      <div class="card section" id="sec-roster"><h2>Team (${d.roster.length})</h2><ul class="plain">${d.roster.map((m) =>
        `<li class="row between"><b>${esc(m.name)}</b><span class="muted small">${m.is_captain ? 'Captain' : 'Joined ' + esc(when(m.joined_at))}</span></li>`).join('')}</ul></div>
      <div class="card" id="sec-filled"><h2>Filled roles (${d.filled_roles.length})</h2><ul class="plain">${d.filled_roles.map((r) =>
        `<li class="row between"><b>${esc(r.name)}</b><span>${esc(r.member_name)}</span></li>`).join('')}</ul></div>
      <div class="card" id="sec-open"><h2>Open roles (${d.open_roles.length})</h2>
        ${d.open_roles.length ? `<ul class="plain">${d.open_roles.map((r) => `<li class="row between"><b>${esc(r.name)}</b><span>${skillPills(r.required_skills)}</span></li>`).join('')}</ul>
          <a class="btn primary section" href="#/project/${p.id}/assistant">Find teammates</a>` : '<p class="muted">No open roles. The team is complete.</p>'}</div>
      <div class="card" id="sec-pending"><h2>Pending invitations (${d.pending_invitations.length})</h2>
        <p class="muted small">Sent and waiting for a reply. The role stays open until someone accepts.</p>
        ${d.pending_invitations.length ? `<ul class="plain">${d.pending_invitations.map(invRow).join('')}</ul>` : '<p class="muted">None waiting.</p>'}</div>
      <div class="card" id="sec-drafts"><h2>Drafts to review (${d.drafts.length})</h2>
        <p class="muted small">Not sent. Nobody has been notified.</p>
        ${d.drafts.length ? `<ul class="plain">${d.drafts.map(invRow).join('')}</ul>` : '<p class="muted">No drafts.</p>'}</div>`;
  };
  await draw();
  showLiveState();
  // Polling fallback so a teammate accepting on another device shows up without a manual refresh.
  state.timers.push(setInterval(() => { if (!document.hidden && !$('dialog[open]')) draw().then(showLiveState).catch(() => {}); }, 8000));
}
actions.reload = () => router();
actions.jump = (el) => document.getElementById(el.dataset.to).scrollIntoView({ behavior: 'smooth', block: 'start' });

// ---------- assistant -------------------------------------------------------------------------
function assistState(projectId) {
  if (!state.assist[projectId]) {
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem('ss_assist_' + projectId)); } catch { /* ignore */ }
    state.assist[projectId] = saved || { text: '', answer: null, error: null, drafts: null };
  }
  return state.assist[projectId];
}
function saveAssist(projectId) {
  try { sessionStorage.setItem('ss_assist_' + projectId, JSON.stringify(state.assist[projectId])); } catch { /* ignore */ }
}

function candidateBlock(role, c, checked) {
  const canInvite = role.role_id != null;
  return `<label class="check" style="margin-top:10px">
    ${canInvite ? `<input type="checkbox" name="pick" value="${role.role_id}:${c.user_id}" ${checked ? 'checked' : ''}>` : ''}
    <span><b>${esc(c.name)}</b> <span class="pill ok">Full match</span>
      <br><span class="small"><b>Why this person?</b> ${esc(c.why)}</span>
      <ul class="facts">${c.evidence.map((e) => `<li>${esc(e)}</li>`).join('')}</ul></span></label>`;
}

function resultHtml(project, answer) {
  const r = answer.result;
  const full = r.view === 'full_proposal';
  const roleCards = r.roles.map((role) => `<div class="card ${role.recommended ? 'ok' : 'bad'}">
      <div class="row between"><h3>${esc(role.role_name)}</h3><span>${skillPills(role.required_skills)}</span></div>
      ${role.role_id == null ? `<div class="banner warn small">Not a saved role on ${esc(project.name)} yet.
        <button class="small" data-act="addAdhocRole" data-name="${esc(role.role_name)}" data-skills="${esc(role.required_skills.join(','))}">Add role to project</button></div>` : ''}
      ${role.recommended ? candidateBlock(role, role.recommended, true)
        : `<p><span class="pill bad">Not covered</span> ${esc(role.adjustment.text)}</p>
           ${role.adjustment.window ? `<button class="small" data-act="tryWindow" data-day="${role.adjustment.window.day}" data-start="${role.adjustment.window.start}" data-end="${role.adjustment.window.end}">Try that window</button>` : ''}`}
      ${role.alternates.length ? `<details style="margin-top:10px"><summary>${role.alternates.length} other full match${role.alternates.length > 1 ? 'es' : ''}</summary>
        ${role.alternates.map((c) => candidateBlock(role, c, false)).join('')}</details>` : ''}
    </div>`).join('');

  const partials = r.partials.length ? `<div class="card warn"><h3>Partial matches — not fully available</h3>
      <p class="muted small">They have the skills but can attend only part of ${esc(r.window.label)}. They are not counted as covering a role.</p>
      <ul class="plain">${r.partials.map((c) => `<li><div class="row between"><b>${esc(c.name)}</b><span class="pill warn">${esc(c.role_name)}</span></div>
        <div class="small">Overlap: <b>${esc(c.overlap_label)}</b> · ${hours(c.overlap_minutes)} of ${hours(r.window.minutes)} · <b>${c.overlap_pct}%</b> of the session</div>
        <div class="meter" role="img" aria-label="${c.overlap_pct}% of the session"><i style="width:${c.overlap_pct}%"></i></div>
        <div class="small muted" style="margin-top:4px">${esc(c.why)}</div></li>`).join('')}</ul></div>` : '';

  const dropouts = r.dropouts.length ? `<div class="card bad"><h3>Dropped out after your change</h3>
      <ul class="plain">${r.dropouts.map((d) => `<li><b>${esc(d.name)}</b> <span class="pill plain">${esc(d.role_name)}</span>
        <div class="small">Matched for ${esc(d.previous_window)}. ${esc(d.reason)}</div></li>`).join('')}</ul></div>` : '';

  const kickoff = r.kickoff ? `<div class="card"><h3>2-hour kickoff plan</h3>
      <p class="muted small">Inside the working window, ${esc(r.window.label)} IST.</p>
      <div class="timeline">${r.kickoff.map((k) => `<div><b>${esc(k.label)} · ${esc(k.title)}</b><span class="small muted">${esc(k.detail)}</span></div>`).join('')}</div></div>` : '';

  const anyInvitable = r.roles.some((role) => role.role_id != null && (role.recommended || role.alternates.length));
  return `<div class="banner ${full ? 'ok' : 'warn'}"><b>${full ? 'Full proposal' : 'Near-miss'}</b> ·
      ${r.covered_count} of ${r.role_count} roles covered for ${esc(r.window.label)} IST</div>
    <div class="card"><p>${esc(answer.narrative)}</p>
      <p class="small"><b>Next step:</b> ${esc(answer.next_step)}</p>
      <p class="small muted">Tools used: ${answer.tool_calls.map((t) => `<code>${esc(t.tool)}</code>`).join(', ') || 'none'} ·
        mode: ${answer.mode === 'live' ? 'live AI' : 'demo mode'}</p></div>
    ${full ? '' : dropouts}
    <form data-form="draftSelected">${roleCards}
      ${full ? dropouts : ''}${partials}${kickoff}
      ${anyInvitable ? `<div class="card"><button class="primary" type="submit">Draft invitations for ticked people</button>
        <p class="muted small" style="margin-top:8px">Drafting sends nothing. You review, edit and approve each invitation yourself.</p></div>` : ''}
    </form>`;
}

async function renderAssistant(id) {
  const p = await api('/projects/' + id);
  if (!p.is_captain) throw new Error('Only the captain can use the assistant for this project');
  const st = assistState(id);
  const a = st.answer;
  const interp = a && a.interpretation;
  const roleChoices = [...p.open_roles.map((r) => r.name),
    ...(interp ? interp.roles.map((r) => r.name) : [])].filter((n, i, all) => all.indexOf(n) === i);
  const example = `I already handle Python and backend. Find a frontend developer and a pitch teammate for ${p.window.label.split(' ')[0]} from 2 to 6 PM.`;

  view.innerHTML = `<a class="back" href="#/project/${p.id}">← ${esc(p.name)}</a>
    <div class="row between"><h1>Find teammates</h1>${modeBadge()}</div>
    <p class="muted small">${esc(state.meta.assistant.detail)}</p>
    <form class="card" data-form="askAssistant" data-project="${p.id}">
      <label for="goal">Tell the assistant what you need</label>
      <textarea id="goal" name="text" maxlength="600" placeholder="${esc(example)}">${esc(st.text)}</textarea>
      <div class="row section">
        <button class="primary" type="submit">Find matches</button>
        ${native && native.startVoice ? '<button type="button" data-act="voice" aria-label="Speak your goal"><svg class="icon sm" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg>Speak</button>' : ''}
        <button type="button" class="ghost small" data-act="useExample" data-text="${esc(example)}">Use example</button>
        ${a ? '<button type="button" class="ghost small" data-act="newChat">Start over</button>' : ''}
      </div>
      <p class="muted small" style="margin-top:8px">The assistant can only search for matches and write drafts. It cannot send anything.</p>
    </form>
    <details class="card"><summary>How matching works</summary><p class="small" style="margin-top:8px">${esc(state.meta.rule)}</p></details>
    ${st.error ? `<div class="card bad"><h3>The live assistant failed</h3><p>${esc(st.error)}</p>
      <button data-act="runDemo">Run this request in demo mode instead</button>
      <p class="muted small" style="margin-top:8px">Demo mode uses a deterministic parser and the same matching, drafting and approval.</p></div>` : ''}
    ${a && a.question ? `<div class="card warn"><h3>The assistant says</h3><p>${esc(a.question)}</p>
      <p class="muted small">${esc(a.narrative || '')} Answer in the box above.</p></div>` : ''}
    ${interp ? `<form class="card" data-form="rerun">
      <h3>What I understood — correct anything that is wrong</h3>
      <div class="field"><label>Roles to find</label><div class="stack">${roleChoices.map((n) =>
        `<label class="check"><input type="checkbox" name="role" value="${esc(n)}" ${interp.roles.some((r) => r.name === n) ? 'checked' : ''}> ${esc(n)}</label>`).join('')}</div></div>
      <div class="grid field">
        <div><label for="i-day">Day</label><select id="i-day" name="day">${dayOptions(interp.day)}</select></div>
        <div><label for="i-start">From (IST)</label><input id="i-start" name="start" type="time" value="${toHHMM(interp.start)}"></div>
        <div><label for="i-end">To (IST)</label><input id="i-end" name="end" type="time" value="${toHHMM(interp.end)}"></div>
      </div>
      ${interp.notes.length ? `<ul class="facts">${interp.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
      ${interp.differs_from_project ? `<p class="small muted section">The project's saved session is ${esc(interp.project_window_label)}. Approving an invitation for ${esc(interp.window_label)} updates it.</p>` : ''}
      <div class="row section"><button type="submit">Run again with these</button></div>
    </form>` : ''}
    <div id="assist-result">${a && a.result ? resultHtml(p, a) : ''}</div>
    ${st.drafts ? draftsHtml(st.drafts) : ''}`;
}

function draftsHtml(out) {
  return `<div class="card ok" id="drafts"><h3>Drafts created: ${out.drafts.length} · sent: 0</h3>
    <p class="muted small">Nobody has been notified. Open a draft to edit it and approve it.</p>
    <ul class="plain">${out.drafts.map((d) => `<li class="row between"><span><b>${esc(d.to_name)}</b> · ${esc(d.role_name)}<br>${statusPill(d.status)}</span>
      <a class="btn small primary" href="#/invitation/${d.id}">Review &amp; approve</a></li>`).join('')}
    ${out.skipped.map((s) => `<li class="small"><span class="pill warn">Skipped</span> ${esc(s.reason)}</li>`).join('')}</ul></div>`;
}

async function sendToAssistant(projectId, payload) {
  const st = assistState(projectId);
  st.error = null; st.drafts = null;
  const body = { project_id: Number(projectId), conversation_id: st.answer ? st.answer.conversation_id : null, ...payload };
  st.lastBody = body;
  try {
    const answer = await api('/assistant/message', { method: 'POST', body });
    if (answer.drafts) st.drafts = answer.drafts;
    // A question keeps the last proposal on screen but replaces the question text.
    st.answer = answer.result || !st.answer ? answer : { ...st.answer, question: answer.question, conversation_id: answer.conversation_id };
    if (answer.result) st.answer.question = null;
  } catch (err) {
    if (err.status === 502 && err.detail && err.detail.offer_demo) st.error = err.message; else throw err;
  } finally {
    saveAssist(projectId);
    await renderAssistant(projectId);
    playEnter($('#assist-result form') || $('#assist-result'));
  }
}
const currentProjectId = () => (location.hash.match(/^#\/project\/(\d+)/) || [])[1];

actions.askAssistant = async (form) => {
  const text = new FormData(form).get('text').trim();
  if (!text) { toast('Type what you need first'); return; }
  assistState(form.dataset.project).text = text;
  await sendToAssistant(form.dataset.project, { text });
};
actions.rerun = async (form) => {
  const f = new FormData(form);
  const id = currentProjectId();
  const roles = f.getAll('role').map((name) => {
    const known = assistState(id).answer.interpretation.roles.find((r) => r.name === name);
    return { name, required_skills: known ? known.required_skills : [] };
  });
  if (!roles.length) { toast('Tick at least one role'); return; }
  await sendToAssistant(id, { text: '', overrides: {
    day: Number(f.get('day')), start: fromHHMM(f.get('start')), end: fromHHMM(f.get('end')), roles } });
};
actions.tryWindow = async (el) => sendToAssistant(currentProjectId(), { text: '', overrides: {
  day: Number(el.dataset.day), start: Number(el.dataset.start), end: Number(el.dataset.end) } });
actions.runDemo = async () => {
  const id = currentProjectId();
  await sendToAssistant(id, { ...assistState(id).lastBody, force_demo: true });
};
actions.useExample = (el) => { $('#goal').value = el.dataset.text; $('#goal').focus(); };
actions.newChat = async () => {
  const id = currentProjectId();
  state.assist[id] = { text: '', answer: null, error: null, drafts: null };
  saveAssist(id); await renderAssistant(id);
};
// Voice: Android speech recognition fills the box. Nothing is submitted until the user taps Find matches.
actions.voice = () => native.startVoice();
window.onVoiceResult = (text) => {
  const box = $('#goal');
  if (!box) return;
  box.value = text; box.focus();
  toast('Check what I heard, edit it if needed, then tap Find matches');
};
window.onVoiceError = (message) => toast(message);

actions.addAdhocRole = async (el) => {
  const id = currentProjectId();
  const p = await api('/projects/' + id);
  const roles = p.roles.filter((r) => r.filled_by !== p.captain_id)
    .map((r) => ({ id: r.id, name: r.name, required_skills: r.required_skills }));
  roles.push({ name: el.dataset.name, required_skills: list(el.dataset.skills) });
  await api('/projects/' + id, { method: 'PUT', body: { name: p.name, goal: p.goal, category: p.category,
    window: { day: p.window.day, start: p.window.start, end: p.window.end }, roles } });
  toast(`${el.dataset.name} added to ${p.name}`);
  await sendToAssistant(id, { text: '', overrides: {} , force_demo: true });
};
actions.draftSelected = async (form) => {
  const id = currentProjectId();
  const st = assistState(id);
  const selections = new FormData(form).getAll('pick').map((v) => {
    const [role_id, user_id] = v.split(':').map(Number);
    return { role_id, user_id };
  });
  if (!selections.length) { toast('Tick at least one person'); return; }
  st.drafts = await api('/assistant/draft', { method: 'POST',
    body: { project_id: Number(id), conversation_id: st.answer.conversation_id, selections } });
  saveAssist(id);
  await renderAssistant(id);
  const el = $('#drafts'); if (el) el.scrollIntoView({ behavior: 'smooth' });
};

// ---------- invitations ----------------------------------------------------------------------
async function renderInvitations() {
  const box = store.get('ss_inv_box') || 'received';
  const items = await api('/invitations?box=' + box);
  view.innerHTML = `<h1>Invitations</h1>
    <div class="tabs"><button data-act="invBox" data-box="received" class="${box === 'received' ? 'active' : ''}">Received</button>
      <button data-act="invBox" data-box="sent" class="${box === 'sent' ? 'active' : ''}">Sent &amp; drafts</button></div>
    ${items.length ? items.map((i) => `<a class="card link" href="#/invitation/${i.id}">
      <div class="row between"><h3>${esc(i.project_name)} · ${esc(i.role_name)}</h3>${statusPill(i.status)}</div>
      <p class="small muted">${box === 'sent' ? 'To ' + esc(i.to_name) : 'From ' + esc(i.from_name)} · ${esc(i.window.label)} IST</p></a>`).join('')
      : `<div class="card empty">${box === 'received' ? 'No invitations yet. A draft a captain has not approved never shows up here.' : 'You have not drafted or sent any invitations.'}</div>`}`;
}
actions.invBox = (el) => { store.set('ss_inv_box', el.dataset.box); renderInvitations(); };

async function renderInvitation(id) {
  const i = await api('/invitations/' + id);
  const mine = i.from_user === state.user.id;
  const why = i.evidence && i.evidence.evidence
    ? `<details open><summary>Why this person?</summary><ul class="facts">${i.evidence.evidence.map((e) => `<li>${esc(e)}</li>`).join('')}</ul></details>` : '';
  let body;
  if (mine && i.status === 'draft') {
    body = `<div class="banner warn"><b>Draft.</b> Nothing has been sent and ${esc(i.to_name)} has not been notified.</div>
      <form data-form="saveDraft" data-id="${i.id}">
        <label for="msg">Message to ${esc(i.to_name)} (you can edit it)</label>
        <textarea id="msg" name="message" maxlength="1500" required>${esc(i.message)}</textarea>
        ${i.changes_project_window ? `<div class="banner section small">Sending also sets ${esc(i.project_name)}'s working session to
          <b>${esc(i.window.label)}</b> (currently ${esc(i.project_window_label)}).</div>` : ''}
        <div class="row section"><button type="submit">Save edits</button>
          <button type="button" class="primary" data-act="approve" data-id="${i.id}">Approve &amp; send</button>
          <button type="button" class="danger ghost" data-act="discard" data-id="${i.id}">Discard draft</button></div>
      </form>`;
  } else if (!mine && i.status === 'sent') {
    body = `<p style="white-space:pre-wrap">${esc(i.message)}</p>
      ${i.role_open ? `<div class="row section"><button class="primary" data-act="accept" data-id="${i.id}">Accept and join</button>
        <button data-act="decline" data-id="${i.id}">Decline</button></div>`
        : '<div class="banner warn">This role has already been filled.</div>'}`;
  } else {
    body = `<p style="white-space:pre-wrap">${esc(i.message)}</p>
      ${i.sent_at ? `<p class="small muted">Sent ${esc(when(i.sent_at))}${i.responded_at ? ' · answered ' + esc(when(i.responded_at)) : ''}</p>` : ''}
      ${i.status === 'accepted' ? `<a class="btn primary" href="#/project/${i.project_id}">Open the team</a>` : ''}
      ${mine && i.status === 'sent' ? `<button class="small danger ghost" data-act="discard" data-id="${i.id}">Withdraw invitation</button>` : ''}`;
  }
  view.innerHTML = `<a class="back" href="#/invitations">← Invitations</a>
    <div class="card"><div class="row between"><h1>${esc(i.role_name)}</h1>${statusPill(i.status)}</div>
      <p class="small"><a href="#/project/${i.project_id}">${esc(i.project_name)}</a> · ${esc(i.window.label)} IST ·
        ${mine ? 'to ' + esc(i.to_name) : 'from ' + esc(i.from_name)}</p>
      ${body}</div>
    ${mine ? `<div class="card">${why}</div>` : ''}`;
}
actions.saveDraft = async (form) => {
  await api('/invitations/' + form.dataset.id, { method: 'PUT', body: { message: $('#msg').value } });
  toast('Draft saved');
};

// One key per draft per page load: a double tap or a retry reuses it, so the server sends once.
const idempotencyKeys = {};
async function confirmApproval(inv) {
  // Android: fingerprint / face (or the phone's PIN) through the native bridge. Web: an explicit confirm step.
  // Either way the server still checks that this is the captain and sends at most once.
  if (native) {
    const outcome = await new Promise((resolve) => {
      window.onBiometricResult = (ok, why) => resolve(ok ? 'ok' : why);
      native.confirmBiometric(`Send invitation to ${inv.to_name}`);
    });
    if (outcome === 'ok') return true;
    if (outcome !== 'unavailable') { toast('Not sent: approval was cancelled'); return false; }
    // The phone has no fingerprint, face or screen lock at all: fall back to the confirm step.
  }
  return confirmDialog('Send this invitation?',
    `<p>${esc(inv.to_name)} will be notified and can accept the <b>${esc(inv.role_name)}</b> role on ${esc(inv.project_name)}.</p>
     <p class="muted small">This is the only step that sends anything.</p>`, 'Approve & send');
}
actions.approve = async (el) => {
  const id = el.dataset.id;
  await api('/invitations/' + id, { method: 'PUT', body: { message: $('#msg').value } });   // keep unsaved edits
  const inv = await api('/invitations/' + id);
  if (!(await confirmApproval(inv))) return;
  el.disabled = true;
  idempotencyKeys[id] = idempotencyKeys[id] || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
  try {
    const out = await api(`/invitations/${id}/approve`, { method: 'POST', body: { confirm: true },
      headers: { 'Idempotency-Key': idempotencyKeys[id] } });
    toast(out.newly_sent ? `Invitation sent to ${inv.to_name}` : 'Already sent — nothing was sent twice');
    await renderInvitation(id);
  } finally { el.disabled = false; }
};
actions.discard = async (el) => {
  if (!(await confirmDialog('Cancel this invitation?', '<p>It can no longer be sent or accepted.</p>', 'Cancel invitation'))) return;
  await api('/invitations/' + el.dataset.id, { method: 'DELETE' });
  location.hash = '#/invitations';
};
actions.accept = async (el) => {
  el.disabled = true;
  try {
    const out = await api(`/invitations/${el.dataset.id}/accept`, { method: 'POST' });
    toast('You joined the team');
    location.hash = '#/project/' + out.invitation.project_id;
  } catch (err) { toast(err.message); await renderInvitation(el.dataset.id); }
};
actions.decline = async (el) => {
  if (!(await confirmDialog('Decline this invitation?', '<p>The captain will be told. The role stays open.</p>', 'Decline'))) return;
  await api(`/invitations/${el.dataset.id}/decline`, { method: 'POST' });
  await renderInvitation(el.dataset.id);
};

// ---------- inbox -------------------------------------------------------------------------------
async function renderInbox() {
  const { items } = await api('/notifications');
  let push = { server_configured: false, my_devices: 0 };
  try { push = await api('/push/status'); } catch { /* the inbox does not depend on it */ }
  let phone = null;
  try { phone = native && native.pushStatus ? JSON.parse(native.pushStatus()) : null; } catch { /* ignore */ }
  const pushLine = !push.server_configured
    ? 'Remote push is not set up on this server (no Firebase credentials), so new items arrive as inbox updates only.'
    : push.my_devices
      ? `Remote push is on for ${push.my_devices} of your phones. Items sent that way are marked “push”.`
      : 'Remote push is set up on the server, but none of your phones is registered yet.';
  view.innerHTML = `<h1>Inbox</h1>
    <p class="muted small">In-app inbox, stored on the server. It works without push notifications. ${pushLine}
      ${phone ? `This phone: ${esc(phone.summary)}` : ''}</p>
    ${items.length ? items.map((n) => `<a class="card link" href="${n.invitation_id ? '#/invitation/' + n.invitation_id : '#/project/' + n.project_id}">
      <div class="row between"><h3>${esc(n.title)}</h3>${n.is_read ? '' : '<span class="pill">New</span>'}</div>
      <p class="small">${esc(n.body)}</p>
      <p class="small muted">${esc(when(n.created_at))} · ${n.channel === 'push' ? 'inbox + verified remote push' : 'inbox update (no remote push)'}</p></a>`).join('')
      : '<div class="card empty">Your inbox is empty.</div>'}`;
  if (items.some((n) => !n.is_read)) { await api('/notifications/read', { method: 'POST' }); refreshUnread(); }
}

// ---------- profile -----------------------------------------------------------------------------
const slotRow = (s = { day: 5, start: 840, end: 1080 }) => `<div class="slot-row">
  <select name="slot_day" aria-label="Day">${dayOptions(s.day)}</select>
  <input name="slot_start" type="time" aria-label="From" value="${toHHMM(s.start)}">
  <input name="slot_end" type="time" aria-label="To" value="${toHHMM(s.end)}">
  <button type="button" class="small ghost" data-act="removeRow">Remove</button></div>`;

async function renderProfile() {
  if (native) { native.openProfile(); location.hash = '#/feed'; return; }   // any link to the profile opens the native screen
  const u = state.user = await api('/me');
  view.innerHTML = `<h1>Your profile</h1>
    <p class="muted small">${esc(u.email)} · one profile, shared by the web and the Android app. Captains are matched against exactly what you enter here.</p>
    <form class="card" data-form="saveProfile">
      <div class="field"><label for="u-name">Name</label><input id="u-name" name="name" required maxlength="80" value="${esc(u.name)}"></div>
      <div class="field"><label for="u-skills">Skills (comma separated)</label><input id="u-skills" name="skills" value="${esc(u.skills.join(', '))}" placeholder="React, Python, Pitching"></div>
      <div class="field"><label for="u-roles">Preferred roles (comma separated)</label><input id="u-roles" name="preferred_roles" value="${esc(u.preferred_roles.join(', '))}" placeholder="Frontend developer"></div>
      <div class="field"><label for="u-exp">Project experience</label><textarea id="u-exp" name="experience" maxlength="600" placeholder="One or two sentences: what have you built or done?">${esc(u.experience)}</textarea></div>
      <h3>When you are available (India Standard Time)</h3>
      <div id="slot-rows">${u.availability.map(slotRow).join('')}</div>
      <button type="button" class="small" data-act="addSlot">Add a time</button>
      <div class="row end section"><button class="primary" type="submit">Save profile</button></div>
    </form>`;
}
actions.addSlot = () => $('#slot-rows').insertAdjacentHTML('beforeend', slotRow());
actions.saveProfile = async (form) => {
  const f = new FormData(form);
  const availability = $$('#slot-rows .slot-row').map((row) => ({
    day: Number($('[name="slot_day"]', row).value),
    start: fromHHMM($('[name="slot_start"]', row).value),
    end: fromHHMM($('[name="slot_end"]', row).value),
  }));
  if (availability.some((s) => !(s.start < s.end))) { toast('Each time must end after it starts'); return; }
  state.user = await api('/me', { method: 'PUT', body: {
    name: f.get('name'), skills: list(f.get('skills')), preferred_roles: list(f.get('preferred_roles')),
    experience: f.get('experience'), availability } });
  toast('Profile saved');
};

// ---------- join with a team code (QR scanning arrives in Phase 3) ---------------------------------
async function renderJoin(code) {
  let preview = null; let error = null;
  if (code) { try { preview = await api('/join/' + encodeURIComponent(code)); } catch (err) { error = err.message; } }
  view.innerHTML = `<a class="back" href="#/feed">← Projects</a><h1>Join a team</h1>
    <form class="card" data-form="lookupCode">
      <label for="code">Team join code</label>
      <div class="row"><input id="code" name="code" style="flex:1" required value="${esc(code || '')}" placeholder="e.g. FINPULSE-2026" autocapitalize="characters">
        <button type="submit">Look up</button></div>
      ${native && native.scanQr ? `<div class="row section"><button type="button" class="primary" data-act="scanQr">Scan team QR</button>
        <span class="muted small">or type the code above</span></div>`
        : '<p class="muted small" style="margin-top:8px">In the Android app you can scan the team QR instead of typing.</p>'}
    </form>
    ${error ? `<div class="card bad"><p>${esc(error)}</p></div>` : ''}
    ${preview ? `<div class="card"><h2>${esc(preview.project.name)}</h2><p>${esc(preview.project.goal)}</p>
      <p class="small">Captain ${esc(preview.project.captain_name)} · ${esc(preview.project.window.label)} IST · team of ${preview.project.team_size}</p>
      ${preview.project.is_member ? '<div class="banner ok">You are already on this team.</div>'
        : preview.open_roles.length ? `<form data-form="joinTeam" data-code="${esc(code)}">
          <h3>Choose a role</h3>
          <div class="stack">${preview.open_roles.map((r) => `<label class="check"><input type="radio" name="role_id" value="${r.id}" ${r.eligible ? '' : 'disabled'} required>
            <span><b>${esc(r.name)}</b> ${r.eligible ? (r.fit === 'full' ? '<span class="pill ok">You qualify</span>' : '<span class="pill warn">Skills fit · check the hours</span>') : '<span class="pill plain">Not eligible</span>'}
            <br><span class="small muted">${esc(r.why)}</span></span></label>`).join('')}</div>
          <label class="check section"><input type="checkbox" name="confirm" required> <span>I confirm I want to join this team in the role I chose.</span></label>
          <div class="row section"><button class="primary" type="submit">Join team</button></div></form>`
        : '<div class="banner warn">This team has no open roles left.</div>'}</div>` : ''}`;
}
// QR scanning is native (camera). The shell answers with onQrResult(text) or onQrError(message).
actions.scanQr = () => native.scanQr();
window.onQrResult = (text) => {
  const found = String(text).trim().match(/(?:join\/|^)([A-Za-z0-9][A-Za-z0-9-]{3,39})\/?$/);
  if (!found) { toast('That QR code is not a SquadSync team code'); return; }
  const next = '#/join/' + encodeURIComponent(found[1].toUpperCase());
  if (location.hash === next) router(); else location.hash = next;     // preview first; joining needs a confirm
};
window.onQrError = (message) => toast(message);
// A tapped notification opens the invitation it is about.
window.openInvitation = (id) => { location.hash = '#/invitation/' + Number(id); };

actions.lookupCode = (form) => {
  const next = '#/join/' + encodeURIComponent(new FormData(form).get('code').trim());
  if (location.hash === next) router(); else location.hash = next;
};
actions.joinTeam = async (form) => {
  const f = new FormData(form);
  try {
    const p = await api('/join/' + encodeURIComponent(form.dataset.code), { method: 'POST',
      body: { role_id: Number(f.get('role_id')), confirm: f.get('confirm') === 'on' } });
    toast('You joined ' + p.name);
    location.hash = '#/project/' + p.id;
  } catch (err) { toast(err.message); router(); }   // e.g. the role was filled after the preview opened
};

router();
