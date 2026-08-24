function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// Themed replacement for window.confirm(). Resolves true/false; never
// rejects. Escape, backdrop click, and the Cancel button all resolve false.
export function confirmDialog({ title, message, confirmLabel = 'Confirm', danger = false }) {
  return new Promise(resolve => {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
      <div class="modal" role="alertdialog" aria-modal="true" aria-labelledby="modalTitle" aria-describedby="modalMessage">
        <div class="modal-title" id="modalTitle">${escHtml(title)}</div>
        <div class="modal-message" id="modalMessage">${escHtml(message)}</div>
        <div class="modal-actions">
          <button class="modal-btn modal-cancel" type="button">Cancel</button>
          <button class="modal-btn ${danger ? 'modal-danger' : 'modal-primary'}" type="button">${escHtml(confirmLabel)}</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    function cleanup(result) {
      document.removeEventListener('keydown', onKey);
      overlay.remove();
      resolve(result);
    }
    function onKey(e) {
      if (e.key === 'Escape') cleanup(false);
    }

    document.addEventListener('keydown', onKey);
    overlay.addEventListener('click', e => { if (e.target === overlay) cleanup(false); });
    overlay.querySelector('.modal-cancel').addEventListener('click', () => cleanup(false));

    const confirmBtn = overlay.querySelector(danger ? '.modal-danger' : '.modal-primary');
    confirmBtn.addEventListener('click', () => cleanup(true));
    confirmBtn.focus();
  });
}

// Themed replacement for window.prompt(). Resolves the trimmed string, or
// null if cancelled/empty. Escape, backdrop click, and Cancel resolve null.
export function promptDialog({ title, placeholder = '', confirmLabel = 'Create' }) {
  return new Promise(resolve => {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
        <div class="modal-title" id="modalTitle">${escHtml(title)}</div>
        <input class="modal-input" type="text" placeholder="${escHtml(placeholder)}" autocomplete="off" spellcheck="false">
        <div class="modal-actions">
          <button class="modal-btn modal-cancel" type="button">Cancel</button>
          <button class="modal-btn modal-primary" type="button">${escHtml(confirmLabel)}</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    const input = overlay.querySelector('.modal-input');

    function cleanup(result) {
      document.removeEventListener('keydown', onKey);
      overlay.remove();
      resolve(result);
    }
    function submit() {
      const value = input.value.trim();
      if (value) cleanup(value);
    }
    function onKey(e) {
      if (e.key === 'Escape') cleanup(null);
      if (e.key === 'Enter') submit();
    }

    document.addEventListener('keydown', onKey);
    overlay.addEventListener('click', e => { if (e.target === overlay) cleanup(null); });
    overlay.querySelector('.modal-cancel').addEventListener('click', () => cleanup(null));
    overlay.querySelector('.modal-primary').addEventListener('click', submit);

    input.focus();
  });
}
