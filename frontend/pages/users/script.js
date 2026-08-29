import { initLiveIcon } from '/ui/lib/liveIcon.js';
import { confirmDialog, promptDialog, formDialog } from '/ui/lib/confirmDialog.js';

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function formatDate(sqliteDatetime) {
  if (!sqliteDatetime) return '—';
  // SQLite's datetime('now') is naive UTC "YYYY-MM-DD HH:MM:SS" — treat as such
  const d = new Date(sqliteDatetime.replace(' ', 'T') + 'Z');
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

export async function mount(container) {
  const res = await fetch('/ui/pages/users/index.html', { cache: 'no-store' });
  container.innerHTML = await res.text();

  const liveChipEl = document.getElementById('liveChip');
  const setLive     = initLiveIcon(liveChipEl);
  const liveText    = liveChipEl.querySelector('.live-text');
  const countBadge  = document.getElementById('countBadge');
  const contentEl   = document.getElementById('usersContent');
  const addUserBtn  = document.getElementById('addUserBtn');

  let abortCtrl = null;

  function showError(message) {
    setLive('error');
    liveText.textContent = message;
    setTimeout(load, 3000);
  }

  function renderUsers(users) {
    countBadge.textContent = users.length + (users.length === 1 ? ' user' : ' users');

    if (!users.length) {
      contentEl.innerHTML = '<div class="empty-state">no users</div>';
      return;
    }

    const cards = users.map(u => `
      <div class="card user-card">
        <div class="card-top">
          <span class="device-name">${escHtml(u.username)}</span>
          <span class="conn-badge ${u.role === 'admin' ? 'badge-wired' : 'badge-2ghz'}">${escHtml(u.role)}</span>
        </div>
        <div class="card-data">
          <div class="data-row">
            <span class="data-label">Created</span>
            <span class="data-value">${formatDate(u.created_at)}</span>
          </div>
        </div>
        <div class="user-card-actions">
          <button class="user-action-btn" data-action="reset" data-id="${u.id}" data-username="${escHtml(u.username)}">Reset Password</button>
          ${u.role === 'admin' ? '' : `<button class="user-action-btn danger" data-action="delete" data-id="${u.id}" data-username="${escHtml(u.username)}">Delete</button>`}
        </div>
      </div>
    `).join('');

    contentEl.innerHTML = `<div class="grid">${cards}</div>`;
  }

  async function load() {
    abortCtrl = new AbortController();
    setLive('loading');
    try {
      const r = await fetch('/admin/users', { signal: abortCtrl.signal });
      if (!r.ok) throw new Error(r.status);
      renderUsers(await r.json());
      setLive('online');
    } catch (err) {
      if (err.name === 'AbortError') return;
      setLive('error');
      contentEl.innerHTML = '<div class="error-state">could not load users</div>';
      countBadge.textContent = '';
    }
  }

  async function addUser() {
    const data = await formDialog({
      title: 'Add user',
      confirmLabel: 'Create',
      fields: [
        { name: 'username', label: 'Username', placeholder: 'lowercase letters, numbers, _ or -' },
        { name: 'password', label: 'Password', type: 'password', placeholder: 'at least 8 characters' },
        { name: 'role', label: 'Role', type: 'select', options: [
          { value: 'member', label: 'Member' },
          { value: 'admin', label: 'Admin' },
        ] },
      ],
    });
    if (!data) return;

    try {
      const r = await fetch('/admin/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      });
      const body = await r.json();
      if (!r.ok) { showError(body.detail || 'could not create user'); return; }
      load();
    } catch {
      showError('could not create user');
    }
  }

  async function resetPassword(id, username) {
    const password = await promptDialog({
      title: `Reset password for "${username}"`,
      placeholder: 'new password (min 8 characters)',
      confirmLabel: 'Reset',
    });
    if (!password) return;

    try {
      const r = await fetch(`/admin/users/${id}/reset-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      const body = await r.json();
      if (!r.ok) { showError(body.detail || 'could not reset password'); return; }
      load();
    } catch {
      showError('could not reset password');
    }
  }

  async function deleteUser(id, username) {
    const ok = await confirmDialog({
      title: 'Delete user?',
      message: `"${username}"'s account will be permanently deleted. Their files are left in place — only the account goes away.`,
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;

    try {
      const r = await fetch(`/admin/users/${id}`, { method: 'DELETE' });
      if (!r.ok) {
        const body = await r.json();
        showError(body.detail || 'could not delete user');
        return;
      }
      load();
    } catch {
      showError('could not delete user');
    }
  }

  contentEl.addEventListener('click', e => {
    const btn = e.target.closest('.user-action-btn');
    if (!btn) return;
    const { action, id, username } = btn.dataset;
    if (action === 'reset') resetPassword(id, username);
    else if (action === 'delete') deleteUser(id, username);
  });

  addUserBtn.addEventListener('click', addUser);

  load();

  return function unmount() {
    abortCtrl?.abort();
    container.innerHTML = '';
  };
}
