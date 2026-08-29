import { initLiveIcon } from '/ui/lib/liveIcon.js';

const REFRESH_MS = 10000;

// Persists across mounts so filter state survives page switches
const activeTypes = new Set(['2ghz', '5ghz', 'wired']);

export async function mount(container) {
  const res = await fetch('/ui/pages/clients/index.html', { cache: 'no-store' });
  container.innerHTML = await res.text();

  const setLive    = initLiveIcon(document.getElementById('liveChip'));
  const filterBtn  = document.getElementById('filterBtn');
  const filterMenu = document.getElementById('filterMenu');

  let refreshTimer = null;
  let abortCtrl    = null;
  let allClients   = {};

  // Sync DOM toggle state with persisted activeTypes
  filterMenu.querySelectorAll('.filter-option').forEach(opt => {
    opt.classList.toggle('on', activeTypes.has(opt.dataset.type));
  });
  filterBtn.classList.toggle('filtered', activeTypes.size < 3);

  filterBtn.addEventListener('click', () => {
    const open = filterMenu.classList.toggle('open');
    filterBtn.classList.toggle('active', open);
  });

  const closeFilter = e => {
    if (!filterBtn.closest('.filter-wrap').contains(e.target)) {
      filterMenu.classList.remove('open');
      filterBtn.classList.remove('active');
    }
  };
  document.addEventListener('click', closeFilter);

  filterMenu.addEventListener('click', e => {
    const option = e.target.closest('.filter-option');
    if (!option) return;
    const type = option.dataset.type;
    if (activeTypes.has(type)) {
      if (activeTypes.size === 1) return;
      activeTypes.delete(type);
      option.classList.remove('on');
    } else {
      activeTypes.add(type);
      option.classList.add('on');
    }
    filterBtn.classList.toggle('filtered', activeTypes.size < 3);
    applyFilter();
  });

  function escHtml(str) {
    return String(str ?? '—')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function badgeClass(type) {
    return type === 'wired' ? 'badge-wired' : type === '2ghz' ? 'badge-2ghz' : 'badge-5ghz';
  }

  function badgeLabel(type) {
    if (type === '2ghz') return '2.4 GHz';
    if (type === '5ghz') return '5 GHz';
    return 'Wired';
  }

  function applyFilter() {
    const entries = Object.entries(allClients).filter(([, c]) => activeTypes.has(c.type));
    document.getElementById('countBadge').textContent = entries.length + ' online';

    if (!entries.length) {
      document.getElementById('clientsContent').innerHTML = '<div class="empty-state">no devices match filter</div>';
      return;
    }

    const cards = entries.map(([mac, c]) => `
      <div class="card">
        <div class="card-top">
          <span class="device-name">${escHtml(c.name || mac)}</span>
          <span class="conn-badge ${badgeClass(c.type)}">${badgeLabel(c.type)}</span>
        </div>
        <div class="card-data">
          <div class="data-row">
            <span class="data-label">IP</span>
            <span class="data-value">${escHtml(c.ip)}</span>
          </div>
          <div class="data-row">
            <span class="data-label">MAC</span>
            <span class="data-value">${escHtml(mac)}</span>
          </div>
        </div>
      </div>
    `).join('');

    document.getElementById('clientsContent').innerHTML = `<div class="grid">${cards}</div>`;
  }

  async function fetchClients() {
    abortCtrl = new AbortController();
    setLive('loading');
    try {
      const r = await fetch('/clients/list', { signal: abortCtrl.signal });
      if (!r.ok) throw new Error(r.status);
      allClients = await r.json();
      applyFilter();
      setLive('online');
    } catch (err) {
      if (err.name === 'AbortError') return;
      setLive('error');
      document.getElementById('clientsContent').innerHTML = '<div class="error-state">could not reach router</div>';
      document.getElementById('countBadge').textContent = '';
    }
  }

  function scheduleRefresh() {
    refreshTimer = setTimeout(() => { fetchClients(); scheduleRefresh(); }, REFRESH_MS);
  }

  fetchClients();
  scheduleRefresh();

  return function unmount() {
    clearTimeout(refreshTimer);
    abortCtrl?.abort();
    document.removeEventListener('click', closeFilter);
    container.innerHTML = '';
  };
}
