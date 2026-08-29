function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

const VIDEO_EXTENSIONS = new Set(['mp4', 'webm', 'ogv', 'mov', 'm4v']);
const AUDIO_EXTENSIONS = new Set(['mp3', 'wav', 'ogg', 'm4a', 'flac', 'aac']);
const IMAGE_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'gif', 'webp', 'avif', 'bmp', 'svg']);

const CINEMA_ICON = `<svg width="14" height="12" viewBox="0 0 14 12" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <rect x="1" y="2" width="12" height="8" rx="1.2" stroke="currentColor" stroke-width="1.2"/>
</svg>`;

const ROTATE_ICON = `<svg width="13" height="13" viewBox="0 0 13 13" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <path d="M11 6.5A4.5 4.5 0 1 1 9.3 3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
  <path d="M11 1.5v3h-3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>
</svg>`;

// null for anything else — callers use this to decide whether a file
// click should open the player at all, vs. falling back to download.
export function mediaKind(name) {
  const ext = name.split('.').pop()?.toLowerCase();
  if (VIDEO_EXTENSIONS.has(ext)) return 'video';
  if (AUDIO_EXTENSIONS.has(ext)) return 'audio';
  if (IMAGE_EXTENSIONS.has(ext)) return 'image';
  return null;
}

// kind: 'video' | 'audio' | 'image'. url must already point at something
// the browser can GET directly (range-request support is what makes video
// seeking work — see api/main.py's /storage/download).
export function openMediaPlayer({ kind, url, name }) {
  const rotatable = kind === 'video' || kind === 'image';

  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `
    <div class="modal modal-media" role="dialog" aria-modal="true" aria-labelledby="mediaPlayerTitle">
      <div class="modal-media-header">
        <span class="modal-media-title" id="mediaPlayerTitle">${escHtml(name)}</span>
        ${rotatable ? `<button class="modal-media-rotate" type="button" aria-label="Rotate" title="Rotate">${ROTATE_ICON}</button>` : ''}
        ${rotatable ? `<button class="modal-media-cinema" type="button" aria-pressed="false" aria-label="Cinema mode" title="Cinema mode">${CINEMA_ICON}</button>` : ''}
        <a class="modal-media-download" href="${escHtml(url)}" download="${escHtml(name)}" aria-label="Download ${escHtml(name)}" title="Download">⬇</a>
        <button class="modal-media-close" type="button" aria-label="Close">✕</button>
      </div>
      <div class="modal-media-body">
        ${kind === 'video' ? `<video class="modal-media-el" src="${escHtml(url)}" controls autoplay playsinline></video>` : ''}
        ${kind === 'audio' ? `<audio class="modal-media-el" src="${escHtml(url)}" controls autoplay></audio>` : ''}
        ${kind === 'image' ? `<img class="modal-media-el" src="${escHtml(url)}" alt="${escHtml(name)}">` : ''}
      </div>
    </div>
  `;
  document.body.appendChild(overlay);

  const mediaEl = overlay.querySelector('.modal-media-el');

  function cleanup() {
    document.removeEventListener('keydown', onKey);
    if (kind !== 'image') mediaEl.pause();
    mediaEl.removeAttribute('src');
    if (kind !== 'image') mediaEl.load();
    overlay.remove();
  }
  function onKey(e) {
    if (e.key === 'Escape') cleanup();
  }

  document.addEventListener('keydown', onKey);
  overlay.addEventListener('click', e => { if (e.target === overlay) cleanup(); });
  overlay.querySelector('.modal-media-close').addEventListener('click', cleanup);

  // Rotating the whole element (a video's native controls turn sideways
  // too — an accepted tradeoff for keeping this simple) via CSS
  // transform: rotate() only spins it in place; the element's own layout
  // box stays whatever size it was laid out at. At 90°/270° that means the
  // box needs to be pre-sized to the *rotated* footprint, or it ends up
  // clipped or leaving huge empty gaps — computed here from the media's
  // real pixel dimensions rather than approximated in CSS.
  let rotation = 0;

  function applyRotation() {
    mediaEl.style.transform = rotation ? `rotate(${rotation}deg)` : '';

    const naturalWidth = kind === 'image' ? mediaEl.naturalWidth : mediaEl.videoWidth;
    const naturalHeight = kind === 'image' ? mediaEl.naturalHeight : mediaEl.videoHeight;
    if (rotation % 180 === 0 || !naturalWidth) {
      mediaEl.style.width = '';
      mediaEl.style.height = '';
      return;
    }

    const modalBody = overlay.querySelector('.modal-media-body');
    const maxVisualWidth = modalBody.clientWidth;
    const maxVisualHeight = window.innerHeight * (overlay.classList.contains('cinema-active') ? 0.9 : 0.75);
    const ratio = naturalWidth / naturalHeight;

    // Solve for the largest pre-rotation box whose rotated footprint
    // (width/height swapped) still fits both caps.
    const layoutHeight = Math.min(maxVisualWidth, maxVisualHeight / ratio);
    const layoutWidth = layoutHeight * ratio;
    mediaEl.style.width = `${layoutWidth}px`;
    mediaEl.style.height = `${layoutHeight}px`;
  }

  const rotateBtn = overlay.querySelector('.modal-media-rotate');
  rotateBtn?.addEventListener('click', () => {
    rotation = (rotation + 90) % 360;
    applyRotation();
  });

  const cinemaBtn = overlay.querySelector('.modal-media-cinema');
  cinemaBtn?.addEventListener('click', () => {
    const isCinema = overlay.classList.toggle('cinema-active');
    cinemaBtn.setAttribute('aria-pressed', String(isCinema));
    cinemaBtn.classList.toggle('active', isCinema);
    applyRotation(); // available space changed — re-fit if currently rotated
  });
}
