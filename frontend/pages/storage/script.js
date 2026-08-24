import { initLiveIcon } from '/ui/lib/liveIcon.js';
import { confirmDialog, promptDialog } from '/ui/lib/confirmDialog.js';

// Persists across mounts so navigating away and back keeps your place
let currentPath = '/';

const FOLDER_ICON = `<svg class="item-icon" viewBox="0 0 16 13" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <path d="M1 1.5h4.2l1.3 1.6H15v8.4a1 1 0 0 1-1 1H1a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Z" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>
</svg>`;

const DELETE_ICON = `<svg class="delete-icon" viewBox="0 0 14 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <path d="M1 4h12M5 4V2a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v2M3 4l.7 10.2a1 1 0 0 0 1 .8h4.6a1 1 0 0 0 1-.8L11 4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M5.5 7v5M8.5 7v5" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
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

  let abortCtrl = null;
  let dragDepth = 0;

  // The section title doubles as the path breadcrumb: "STORAGE" at root,
  // "STORAGE / test / nested" once inside folders — each segment but the
  // last is clickable to jump back there. No separate breadcrumb bar.
  function renderTitle() {
    const parts = currentPath.split('/').filter(Boolean);
    let acc = '';
    const crumbs = [{ label: 'storage', path: '/' }];
    for (const part of parts) {
      acc = joinPath(acc, part);
      crumbs.push({ label: part, path: acc });
    }
    sectionTitleEl.innerHTML = crumbs.map((c, i) => `
      <button class="title-crumb" data-path="${escHtml(c.path)}"${i === crumbs.length - 1 ? ' disabled' : ''}>${escHtml(c.label)}</button>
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
        return `
          <div class="card item-card" data-type="folder" data-path="${escHtml(item.path)}">
            <div class="card-top">
              <div class="item-name">
                ${FOLDER_ICON}
                <span class="device-name">${escHtml(item.name)}</span>
              </div>
              <button class="delete-btn" data-path="${escHtml(item.path)}" data-name="${escHtml(item.name)}" data-kind="folder" title="Delete" aria-label="Delete ${escHtml(item.name)}">${DELETE_ICON}</button>
            </div>
          </div>`;
      }
      return `
        <div class="card item-card" data-type="file" data-path="${escHtml(item.path)}">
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

  async function load(path) {
    currentPath = path;
    renderTitle();
    abortCtrl = new AbortController();
    setLive('loading');
    try {
      const r = await fetch(`/storage/list?path=${encodeURIComponent(path)}`, { signal: abortCtrl.signal });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      renderItems(data.items || []);
      setLive('online');
    } catch (err) {
      if (err.name === 'AbortError') return;
      setLive('error');
      contentEl.innerHTML = '<div class="error-state">could not reach storage</div>';
      countBadge.textContent = '';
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
        setTimeout(() => load(currentPath), 3000);
        return;
      }
    }

    load(currentPath);
  }

  // Plain <a download> navigation — the browser streams this straight to
  // disk itself. A fetch()-into-blob approach was tried for custom
  // progress UI, but that buffers the entire file in JS memory first,
  // which doesn't scale to large files; this does.
  async function downloadFile(path) {
    const name = path.split('/').pop();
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
        setTimeout(() => load(currentPath), 4000);
        return;
      }
      if (!r.ok) throw new Error(r.status);
      load(currentPath);
    } catch {
      setLive('error');
      liveText.textContent = `${truncateName(name)} — delete failed`;
      setTimeout(() => load(currentPath), 3000);
    }
  }

  async function createFolder() {
    const name = await promptDialog({ title: 'New folder', placeholder: 'Folder name', confirmLabel: 'Create' });
    if (!name) return;

    const path = joinPath(currentPath, name);
    try {
      const r = await fetch(`/storage/mkdir?path=${encodeURIComponent(path)}`, { method: 'POST' });
      if (!r.ok) throw new Error(r.status);
      load(currentPath);
    } catch {
      setLive('error');
      liveText.textContent = `${truncateName(name)} — could not create folder`;
      setTimeout(() => load(currentPath), 3000);
    }
  }

  sectionTitleEl.addEventListener('click', e => {
    const btn = e.target.closest('.title-crumb');
    if (btn && !btn.disabled) load(btn.dataset.path);
  });

  contentEl.addEventListener('click', e => {
    const delBtn = e.target.closest('.delete-btn');
    if (delBtn) {
      deleteItem(delBtn.dataset.path, delBtn.dataset.name, delBtn.dataset.kind);
      return;
    }
    const card = e.target.closest('.item-card');
    if (!card) return;
    if (card.dataset.type === 'folder') load(card.dataset.path);
    else downloadFile(card.dataset.path);
  });

  uploadBtn.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => {
    uploadFiles([...fileInput.files]);
    fileInput.value = '';
  });
  newFolderBtn.addEventListener('click', createFolder);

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

  load(currentPath);

  return function unmount() {
    abortCtrl?.abort();
    container.innerHTML = '';
  };
}
