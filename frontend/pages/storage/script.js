import { initLiveIcon } from '/ui/lib/liveIcon.js';
import { confirmDialog, promptDialog, formDialog } from '/ui/lib/confirmDialog.js';
import { mediaKind, openMediaPlayer } from '/ui/lib/mediaPlayer.js';

let currentPath = '/';

// The URL is the source of truth for which folder is open — /storage maps
// to virtual path "/", /storage/users/alice maps to "/users/alice", etc.
// (the same virtual-path convention /storage/list already uses, see
// api/security.py resolve_scope/to_virtual: a member's own root already
// *is* "/", so their URLs never carry a /users/<name> prefix).
function pathToUrl(virtualPath) {
  const segments = virtualPath.split('/').filter(Boolean).map(encodeURIComponent);
  return segments.length ? '/storage/' + segments.join('/') : '/storage';
}

function urlToPath(pathname) {
  const rest = pathname.startsWith('/storage') ? pathname.slice('/storage'.length) : '';
  try {
    const segments = rest.split('/').filter(Boolean).map(decodeURIComponent);
    return segments.length ? '/' + segments.join('/') : '/';
  } catch {
    return '/';
  }
}

const FOLDER_ICON = `<svg class="item-icon" viewBox="0 0 16 13" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <path d="M1 1.5h4.2l1.3 1.6H15v8.4a1 1 0 0 1-1 1H1a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Z" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>
</svg>`;

const DELETE_ICON = `<svg class="delete-icon" viewBox="0 0 14 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <path d="M1 4h12M5 4V2a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v2M3 4l.7 10.2a1 1 0 0 0 1 .8h4.6a1 1 0 0 0 1-.8L11 4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M5.5 7v5M8.5 7v5" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
</svg>`;

const LOCK_ICON = `<svg class="item-icon" viewBox="0 0 14 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <rect x="1" y="7" width="12" height="8" rx="1.2" stroke="currentColor" stroke-width="1.2"/>
  <path d="M4 7V4.5a3 3 0 0 1 6 0V7" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
</svg>`;

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function formatSize(bytes) {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, n = bytes;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function formatDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';

  const now = new Date();
  const isToday = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth()
    && d.getDate() === now.getDate();
  if (isToday) return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });

  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function joinPath(base, name) {
  return (base.replace(/\/$/, '') + '/' + name).replace(/\/+/g, '/');
}

function truncateName(name, max = 28) {
  if (name.length <= max) return name;
  const dot = name.lastIndexOf('.');
  const ext = dot > 0 ? name.slice(dot) : '';
  const base = dot > 0 ? name.slice(0, dot) : name;
  const keep = Math.max(max - ext.length - 1, 8);
  return `${base.slice(0, keep)}…${ext}`;
}

function formatDuration(sec) {
  if (!Number.isFinite(sec) || sec < 0) return '—';
  sec = Math.round(sec);
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60), s = sec % 60;
  if (m < 60) return `${m}m ${String(s).padStart(2, '0')}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${String(m % 60).padStart(2, '0')}m`;
}

// XHR (not fetch) so we get real send-progress events. onProgress(loaded,
// total, finishing): finishing=true once all bytes are sent but the server
// is still forwarding to filebrowser server-side — that leg has no
// visibility into the browser, so we just show a "finishing" state for it.
function uploadOne(file, path, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/storage/upload?path=${encodeURIComponent(path)}`);
    xhr.upload.addEventListener('progress', e => {
      if (e.lengthComputable) onProgress(e.loaded, e.total, false);
    });
    xhr.upload.addEventListener('load', () => onProgress(file.size, file.size, true));
    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error('upload failed: ' + xhr.status));
    });
    xhr.addEventListener('error', () => reject(new Error('network error')));
    const form = new FormData();
    form.append('file', file);
    xhr.send(form);
  });
}

export async function mount(container) {
  const res = await fetch('/ui/pages/storage/index.html', { cache: 'no-store' });
  container.innerHTML = await res.text();

  const liveChipEl   = document.getElementById('liveChip');
  const setLive       = initLiveIcon(liveChipEl);
  const liveText      = liveChipEl.querySelector('.live-text');
  const countBadge    = document.getElementById('countBadge');
  const sectionTitleEl = document.getElementById('sectionTitle');
  const contentEl     = document.getElementById('storageContent');
  const uploadBtn     = document.getElementById('uploadBtn');
  const fileInput     = document.getElementById('fileInput');
  const newFolderBtn  = document.getElementById('newFolderBtn');
  const newEncryptedFolderBtn = document.getElementById('newEncryptedFolderBtn');

  let abortCtrl = null;
  let dragDepth = 0;

  // The section title doubles as the path breadcrumb: "STORAGE" at root,
  // "STORAGE / test / nested" once inside folders — each segment but the
  // last is clickable to jump back there. No separate breadcrumb bar.
  //
  // This is an explicit stack of {name, path} rather than derived from
  // splitting currentPath — real for plain folders, but once inside an
  // encrypted folder the real on-disk path segments are opaque generated
  // names (see api/encryption.py's generate_opaque_name), not anything
  // presentable. The stack is built from names known at the moment of
  // navigating (enterFolder), so it always shows the real decrypted name
  // regardless of what the underlying path looks like.
  let breadcrumb = [{ name: 'storage', path: '/' }];

  // Only valid for a path made of real segments — i.e. reconstructing
  // from the URL, which per design never points deeper than an
  // encrypted folder's own (unencrypted) root. Used solely to seed
  // `breadcrumb` on first mount/refresh; regular navigation goes through
  // enterFolder/breadcrumb-click instead, which know the real name
  // without needing to guess it from the path.
  function breadcrumbFromUrlPath(path) {
    const parts = path.split('/').filter(Boolean);
    let acc = '';
    const crumbs = [{ name: 'storage', path: '/' }];
    for (const part of parts) {
      acc = joinPath(acc, part);
      crumbs.push({ name: part, path: acc });
    }
    return crumbs;
  }

  function renderTitle() {
    sectionTitleEl.innerHTML = breadcrumb.map((c, i) => `
      <button class="title-crumb" data-index="${i}"${i === breadcrumb.length - 1 ? ' disabled' : ''}>${escHtml(c.name)}</button>
    `).join('<span class="title-crumb-sep">/</span>');
  }

  function renderItems(items) {
    countBadge.textContent = items.length + (items.length === 1 ? ' item' : ' items');

    if (!items.length) {
      contentEl.innerHTML = '<div class="empty-state">this folder is empty — drop files here to upload</div>';
      return;
    }

    const sorted = [...items].sort((a, b) =>
      a.type !== b.type ? (a.type === 'folder' ? -1 : 1) : a.name.localeCompare(b.name)
    );

    const cards = sorted.map(item => {
      if (item.type === 'folder') {
        // The users folder (admin-only, holds every member's storage) is
        // provisioned by the backend and can't be deleted — no point
        // offering a delete button that will only ever error, and it's
        // marked with its own color so it reads as distinct at a glance.
        const isUsersFolder = item.path === '/users';
        const icon = item.encrypted
          ? LOCK_ICON.replace('item-icon', 'item-icon encrypted-icon')
          : isUsersFolder ? FOLDER_ICON.replace('item-icon', 'item-icon protected-icon') : FOLDER_ICON;
        return `
          <div class="card item-card" data-type="folder" data-path="${escHtml(item.path)}" data-name="${escHtml(item.name)}">
            <div class="card-top">
              <div class="item-name">
                ${icon}
                <span class="device-name">${escHtml(item.name)}</span>
              </div>
              ${isUsersFolder ? '' : `<button class="delete-btn" data-path="${escHtml(item.path)}" data-name="${escHtml(item.name)}" data-kind="folder" title="Delete" aria-label="Delete ${escHtml(item.name)}">${DELETE_ICON}</button>`}
            </div>
          </div>`;
      }
      return `
        <div class="card item-card" data-type="file" data-path="${escHtml(item.path)}" data-name="${escHtml(item.name)}">
          <div class="card-top">
            <button class="delete-btn" data-path="${escHtml(item.path)}" data-name="${escHtml(item.name)}" data-kind="file" title="Delete" aria-label="Delete ${escHtml(item.name)}">${DELETE_ICON}</button>
            <span class="device-name">${escHtml(item.name)}</span>
          </div>
          <div class="card-data">
            <div class="data-row">
              <span class="data-label">Size</span>
              <span class="data-value">${formatSize(item.size)}</span>
            </div>
            <div class="data-row">
              <span class="data-label">Modified</span>
              <span class="data-value">${formatDate(item.modified)}</span>
            </div>
          </div>
        </div>`;
    }).join('');

    contentEl.innerHTML = `<div class="grid">${cards}</div>`;
  }

  // Loops on a wrong passphrase (re-prompting with an updated title
  // rather than failing outright) so a typo doesn't force the user to
  // re-click the folder. Returns false only on cancel or a lockout.
  async function promptForUnlock(path) {
    let title = 'Enter passphrase';
    while (true) {
      const passphrase = await promptDialog({ title, placeholder: 'passphrase', confirmLabel: 'Unlock', type: 'password' });
      if (!passphrase) return false;

      const r = await fetch('/storage/unlock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, passphrase }),
      });
      if (r.ok) return true;
      if (r.status === 401) { title = 'Incorrect passphrase — try again'; continue; }
      if (r.status === 429) { title = 'Too many attempts — wait before trying again'; continue; }
      return false;
    }
  }

  // Once inside an encrypted folder, the real path is opaque generated
  // names — there's nothing meaningful to put in the URL past the
  // encrypted root, so navigation deeper stays client-side only and a
  // refresh always drops back to wherever the zone was entered.
  let inEncryptedZone = false;

  // Returns 'cancelled' if the folder turned out to be locked and the
  // user backed out of the passphrase prompt (Cancel, Escape, or a
  // backdrop click) rather than entering one — callers that navigated
  // here speculatively (enterFolder) use that to undo the navigation
  // instead of leaving a dead-end "locked" screen up for a folder that
  // was never actually opened. Returns nothing meaningful otherwise.
  async function load(path, { push = true } = {}) {
    currentPath = path;
    renderTitle();
    abortCtrl = new AbortController();
    setLive('loading');
    try {
      const r = await fetch(`/storage/list?path=${encodeURIComponent(path)}`, { signal: abortCtrl.signal });
      if (r.status === 403) {
        // The server is the single source of truth for lock state — no
        // client-side "is this unlocked" tracking to keep in sync, we
        // just react to what the request actually told us.
        const unlocked = await promptForUnlock(path);
        if (!unlocked) return 'cancelled';
        return load(path, { push: false });
      }
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();

      if (!(data.encrypted && inEncryptedZone)) {
        const url = pathToUrl(path);
        if (push) history.pushState({ storagePath: path }, '', url);
        else history.replaceState({ storagePath: path }, '', url);
      }
      inEncryptedZone = data.encrypted;

      renderItems(data.items || []);
      // Nested encrypted zones aren't supported — matches
      // storage_create_encrypted_folder's own 400 for this, just
      // surfaced before the click instead of after.
      newEncryptedFolderBtn.disabled = data.encrypted;
      newEncryptedFolderBtn.title = data.encrypted ? "can't nest an encrypted folder inside another" : '';
      setLive('online');
    } catch (err) {
      if (err.name === 'AbortError') return;
      setLive('error');
      contentEl.innerHTML = '<div class="error-state">could not reach storage</div>';
      countBadge.textContent = '';
    }
  }

  // The only place that navigates INTO a folder (as opposed to
  // refreshing the current one) — pushes the real, known-at-click-time
  // name onto the breadcrumb stack before loading. Reverts both the
  // breadcrumb and the displayed listing if the folder was locked and
  // the user cancelled the passphrase prompt, so cancelling behaves like
  // the click never happened rather than stranding you on an error
  // screen for a folder you never actually opened.
  async function enterFolder(path, name) {
    const previousPath = currentPath;
    const previousBreadcrumb = breadcrumb;
    breadcrumb = [...breadcrumb, { name, path }];

    if (await load(path) === 'cancelled') {
      breadcrumb = previousBreadcrumb;
      load(previousPath, { push: false });
    }
  }

  async function uploadFiles(files) {
    if (!files.length) return;

    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      const name = truncateName(file.name);
      const prefix = files.length > 1 ? `(${i + 1}/${files.length}) ` : '';

      setLive('loading');
      liveText.textContent = `${prefix}${name} — starting…`;

      // Speed is smoothed over recent samples rather than a lifetime
      // average, so it reacts to real throughput changes instead of
      // drifting slowly after a fast or slow start.
      let lastLoaded = 0, lastTime = performance.now(), speed = 0;

      try {
        await uploadOne(file, currentPath, (loaded, total, finishing) => {
          if (finishing) {
            liveText.textContent = `${prefix}${name} — finishing…`;
            return;
          }
          const now = performance.now();
          const dt = (now - lastTime) / 1000;
          if (dt > 0.2) {
            const instSpeed = (loaded - lastLoaded) / dt;
            speed = speed ? speed * 0.7 + instSpeed * 0.3 : instSpeed;
            lastLoaded = loaded;
            lastTime = now;
          }
          const eta = speed > 0 ? (total - loaded) / speed : NaN;
          liveText.textContent =
            `${prefix}${name} — ${formatSize(speed)}/s · ${formatSize(loaded)} / ${formatSize(total)} · ${formatDuration(eta)} left`;
        });
      } catch {
        setLive('error');
        liveText.textContent = `${prefix}${name} — upload failed`;
        setTimeout(() => load(currentPath, { push: false }), 3000);
        return;
      }
    }

    load(currentPath, { push: false });
  }

  function playMedia(path, name, kind) {
    openMediaPlayer({ kind, name, url: `/storage/download?path=${encodeURIComponent(path)}` });
  }

  // Plain <a download> navigation — the browser streams this straight to
  // disk itself. A fetch()-into-blob approach was tried for custom
  // progress UI, but that buffers the entire file in JS memory first,
  // which doesn't scale to large files; this does.
  async function downloadFile(path, name) {
    const ok = await confirmDialog({
      title: 'Download file?',
      message: `Download "${name}" to your computer?`,
      confirmLabel: 'Download',
    });
    if (!ok) return;

    const a = document.createElement('a');
    a.href = `/storage/download?path=${encodeURIComponent(path)}`;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  async function deleteItem(path, name, kind) {
    const ok = await confirmDialog({
      title: kind === 'folder' ? 'Delete folder?' : 'Delete file?',
      message: `"${name}" will be permanently deleted. This can't be undone.`,
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;

    try {
      const r = await fetch(`/storage/item?path=${encodeURIComponent(path)}`, { method: 'DELETE' });
      if (r.status === 409) {
        setLive('error');
        liveText.textContent = `${truncateName(name)} — folder must be empty before it can be deleted`;
        setTimeout(() => load(currentPath, { push: false }), 4000);
        return;
      }
      if (!r.ok) throw new Error(r.status);
      load(currentPath, { push: false });
    } catch {
      setLive('error');
      liveText.textContent = `${truncateName(name)} — delete failed`;
      setTimeout(() => load(currentPath, { push: false }), 3000);
    }
  }

  async function createFolder() {
    const name = await promptDialog({ title: 'New folder', placeholder: 'Folder name', confirmLabel: 'Create' });
    if (!name) return;

    const path = joinPath(currentPath, name);
    try {
      const r = await fetch(`/storage/mkdir?path=${encodeURIComponent(path)}`, { method: 'POST' });
      if (!r.ok) throw new Error(r.status);
      load(currentPath, { push: false });
    } catch {
      setLive('error');
      liveText.textContent = `${truncateName(name)} — could not create folder`;
      setTimeout(() => load(currentPath, { push: false }), 3000);
    }
  }

  async function createEncryptedFolder() {
    const data = await formDialog({
      title: 'New encrypted folder',
      confirmLabel: 'Create',
      fields: [
        { name: 'name', label: 'Folder name', placeholder: 'Folder name' },
        { name: 'passphrase', label: 'Passphrase', type: 'password', placeholder: 'at least 8 characters' },
        { name: 'confirmPassphrase', label: 'Confirm passphrase', type: 'password', placeholder: 'repeat passphrase' },
      ],
    });
    if (!data) return;

    if (data.passphrase !== data.confirmPassphrase) {
      setLive('error');
      liveText.textContent = 'passphrases do not match';
      setTimeout(() => load(currentPath, { push: false }), 3000);
      return;
    }

    const path = joinPath(currentPath, data.name);
    try {
      const r = await fetch('/storage/encrypted-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, passphrase: data.passphrase }),
      });
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || String(r.status));
      }
      load(currentPath, { push: false });
    } catch (err) {
      setLive('error');
      liveText.textContent = `${truncateName(data.name)} — ${err.message || 'could not create encrypted folder'}`;
      setTimeout(() => load(currentPath, { push: false }), 3000);
    }
  }

  sectionTitleEl.addEventListener('click', e => {
    const btn = e.target.closest('.title-crumb');
    if (!btn || btn.disabled) return;
    const index = Number(btn.dataset.index);
    const target = breadcrumb[index];
    breadcrumb = breadcrumb.slice(0, index + 1);
    load(target.path);
  });

  contentEl.addEventListener('click', e => {
    const delBtn = e.target.closest('.delete-btn');
    if (delBtn) {
      deleteItem(delBtn.dataset.path, delBtn.dataset.name, delBtn.dataset.kind);
      return;
    }
    const card = e.target.closest('.item-card');
    if (!card) return;
    if (card.dataset.type === 'folder') {
      enterFolder(card.dataset.path, card.dataset.name);
      return;
    }
    const kind = mediaKind(card.dataset.name);
    if (kind) playMedia(card.dataset.path, card.dataset.name, kind);
    else downloadFile(card.dataset.path, card.dataset.name);
  });

  uploadBtn.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => {
    uploadFiles([...fileInput.files]);
    fileInput.value = '';
  });
  newFolderBtn.addEventListener('click', createFolder);
  newEncryptedFolderBtn.addEventListener('click', createEncryptedFolder);

  contentEl.addEventListener('dragover', e => e.preventDefault());
  contentEl.addEventListener('dragenter', e => {
    e.preventDefault();
    dragDepth++;
    contentEl.classList.add('dropzone-active');
  });
  contentEl.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) contentEl.classList.remove('dropzone-active');
  });
  contentEl.addEventListener('drop', e => {
    e.preventDefault();
    dragDepth = 0;
    contentEl.classList.remove('dropzone-active');
    uploadFiles([...e.dataTransfer.files]);
  });

  (async () => {
    const initialPath = urlToPath(location.pathname);
    breadcrumb = breadcrumbFromUrlPath(initialPath);
    // A direct link/refresh landing on a locked folder, cancelled —
    // there's no "previous" screen to fall back to here (unlike
    // enterFolder), so fall back to the storage root instead of leaving
    // the page stuck on its loading skeleton.
    if (await load(initialPath, { push: false }) === 'cancelled') {
      breadcrumb = [{ name: 'storage', path: '/' }];
      load('/', { push: false });
    }
  })();

  return function unmount() {
    abortCtrl?.abort();
    container.innerHTML = '';
  };
}
