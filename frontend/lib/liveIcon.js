const SVG = `<svg class="live-icon" viewBox="0 0 680 680" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <defs>
    <mask id="liveSpokeMask">
      <rect x="0" y="0" width="680" height="680" fill="white"/>
      <circle cx="340" cy="340" r="54" fill="black"/>
    </mask>
  </defs>
  <g mask="url(#liveSpokeMask)">
    <g transform="translate(340,340)">
      <circle r="250" fill="none" stroke="currentColor" stroke-width="28"/>
      <line x1="0" y1="-250" x2="0" y2="250" stroke="currentColor" stroke-width="20"/>
      <line x1="-250" y1="0" x2="250" y2="0" stroke="currentColor" stroke-width="20"/>
      <line x1="-177" y1="-177" x2="177" y2="177" stroke="currentColor" stroke-width="20"/>
      <line x1="177" y1="-177" x2="-177" y2="177" stroke="currentColor" stroke-width="20"/>
      <circle cy="-278" r="24" fill="currentColor"/>
      <circle cy="278"  r="24" fill="currentColor"/>
      <circle cx="-278" r="24" fill="currentColor"/>
      <circle cx="278"  r="24" fill="currentColor"/>
      <circle cx="-197" cy="-197" r="24" fill="currentColor"/>
      <circle cx="197"  cy="-197" r="24" fill="currentColor"/>
      <circle cx="-197" cy="197"  r="24" fill="currentColor"/>
      <circle cx="197"  cy="197"  r="24" fill="currentColor"/>
    </g>
  </g>
  <g transform="translate(340,340)">
    <circle r="57" fill="none" stroke="currentColor" stroke-width="6"/>
    <path d="M0,-60 A30,30 0 0,1 0,0 A30,30 0 0,0 0,60 A60,60 0 0,1 0,-60 Z" fill="currentColor"/>
  </g>
</svg><span class="live-text">connecting</span>`;

const LABELS = { online: 'live', error: 'unreachable', loading: 'connecting' };

export function initLiveIcon(container) {
  container.innerHTML = SVG;
  const icon = container.querySelector('svg');
  const text = container.querySelector('.live-text');

  return function setState(state) {
    icon.setAttribute('class', 'live-icon ' + state);
    text.textContent = LABELS[state] ?? state;
  };
}
