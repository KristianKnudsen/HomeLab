// Renders a themed sign-in form into `container` (reusing the .modal-*
// classes so it looks like the rest of the app's dialogs). Calls
// onSuccess({username, role}) once /auth/login succeeds; never resolves
// on failure, just shows an inline error and lets the user retry.
export function mountLoginForm(container, onSuccess) {
  container.innerHTML = `
    <div class="login-wrap">
      <div class="modal login-card">
        <div class="modal-title">Sign in</div>
        <form class="modal-form" id="loginForm">
          <label class="modal-field-label" for="loginUsername">Username</label>
          <input class="modal-input" id="loginUsername" name="username" type="text" autocomplete="username">
          <label class="modal-field-label" for="loginPassword">Password</label>
          <input class="modal-input" id="loginPassword" name="password" type="password" autocomplete="current-password">
          <div class="login-error" id="loginError" hidden></div>
          <div class="modal-actions">
            <button class="modal-btn modal-primary" type="submit">Sign in</button>
          </div>
        </form>
      </div>
    </div>
  `;

  const form     = container.querySelector('#loginForm');
  const errorEl  = container.querySelector('#loginError');
  const submitBtn = form.querySelector('.modal-primary');

  container.querySelector('#loginUsername').focus();

  form.addEventListener('submit', async e => {
    e.preventDefault();
    const username = form.elements.username.value.trim();
    const password = form.elements.password.value;
    if (!username || !password) return;

    errorEl.hidden = true;
    submitBtn.disabled = true;
    try {
      const r = await fetch('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      const data = await r.json();
      if (!r.ok) {
        errorEl.textContent = data.detail || 'Sign in failed';
        errorEl.hidden = false;
        submitBtn.disabled = false;
        return;
      }
      onSuccess(data);
    } catch {
      errorEl.textContent = 'Could not reach the server';
      errorEl.hidden = false;
      submitBtn.disabled = false;
    }
  });
}
