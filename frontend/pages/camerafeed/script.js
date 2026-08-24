const GO2RTC = `http://${window.location.hostname}:1984`;

const CAMERAS = [
  { id: '1', label: 'Camera 1' },
  // { id: '2', label: 'Camera 2' },
];

async function startStream(videoEl, streamId) {
  const pc = new RTCPeerConnection();

  pc.ontrack = e => { videoEl.srcObject = e.streams[0]; };
  pc.addTransceiver('video', { direction: 'recvonly' });
  pc.addTransceiver('audio', { direction: 'recvonly' });

  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);

  const res = await fetch(`${GO2RTC}/api/webrtc?src=${streamId}`, {
    method: 'POST',
    body: offer.sdp,
    headers: { 'Content-Type': 'application/sdp' },
  });

  await pc.setRemoteDescription({ type: 'answer', sdp: await res.text() });
  return pc;
}

export async function mount(container) {
  const res = await fetch('/ui/pages/camerafeed/index.html', { cache: 'no-store' });
  container.innerHTML = await res.text();

  const grid = document.getElementById('cameraGrid');
  const connections = [];

  for (const cam of CAMERAS) {
    const wrap = document.createElement('div');
    wrap.className = 'camera-wrap';
    wrap.innerHTML = `
      <video class="camera-video" autoplay muted playsinline></video>
      <span class="camera-label">${cam.label}</span>
    `;
    grid.appendChild(wrap);

    const video = wrap.querySelector('video');
    startStream(video, cam.id)
      .then(pc => connections.push(pc))
      .catch(() => { wrap.querySelector('video').replaceWith(Object.assign(document.createElement('div'), { className: 'error-state', textContent: `${cam.label} unreachable` })); });
  }

  return function unmount() {
    connections.forEach(pc => pc.close());
    container.innerHTML = '';
  };
}
