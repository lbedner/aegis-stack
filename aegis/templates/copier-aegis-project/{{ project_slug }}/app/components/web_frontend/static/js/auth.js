// Auth plumbing for the web frontend.
//
// Session auth lives in the `<project>_session` HttpOnly cookie the server sets
// during /login and /register. The browser attaches it automatically on
// same-origin requests, so this file is mostly about handling the
// session-expired case uniformly:
//
// 1. `fetchAuth(path, opts)` - fetch() wrapper that sends credentials,
//    refreshes once on 401, and bounces to /login (or /verify-pending on an
//    email-not-verified 403).
// 2. Global htmx hook - mirrors the same 401/403 handling for hx-get/post.
// 3. The auth pages' Alpine components, registered at the bottom so the
//    pages themselves carry no inline scripts.

// Overseer has its own sign-in and home; everything else, the app's.
function _signIn(path) {
  return path && path.startsWith('/overseer')
    ? { login: '/overseer/login', home: '/overseer' }
    : { login: '/login', home: '/' };
}

function _loginUrlWithNext() {
  // Preserve the current page path as ?next= so a successful sign-in returns
  // the user to where they were. Mirrors the server-side gates.
  const here = window.location.pathname;
  const { login } = _signIn(here);
  if (!here || here === login || !here.startsWith('/')) return login;
  return login + '?next=' + encodeURIComponent(here);
}

// The page asked for: the form's hidden ``next``, which the server has
// already kept to a path on this site (``site_path``), so the rule
// lives in one place.
function _next() {
  const field = document.querySelector('input[name=next]');
  return field ? field.value : '';
}

// A full page load with an expired session lands on sign-in, where the
// refresh cookie can still renew it: try once and go back to the page
// asked for, so only a dead refresh shows the form. Not again within a few
// seconds, so a renewed session the pages still refuse cannot loop.
const RENEW_GUARD_MS = 10000;
const RENEWED_AT = 'aegis.renewedAt';
function _renewThenReturn() {
  try {
    if (Date.now() - Number(sessionStorage.getItem(RENEWED_AT) || 0) < RENEW_GUARD_MS) return;
    sessionStorage.setItem(RENEWED_AT, String(Date.now()));
  } catch (_) {
    return; // no storage to guard the loop with: show the form
  }
  _tryRefresh().then((ok) => {
    if (ok) window.location = _next() || _signIn(window.location.pathname).home;
  });
}

// Single-flight refresh. The server rotates refresh tokens with reuse
// detection: replaying an already-revoked token revokes the whole family.
// A page can fire many authenticated requests in parallel, so when the
// access token expires they all 401 together - each calling /refresh
// independently would have call #2 replay the token call #1 just rotated
// and drop the session. One shared in-flight promise; everyone awaits it.
let _refreshInFlight = null;
function _tryRefresh() {
  if (!_refreshInFlight) {
    _refreshInFlight = fetch('/api/v1/auth/refresh', {
      method: 'POST',
      credentials: 'same-origin',
    })
      .then((r) => r.ok)
      .catch(() => false)
      .finally(() => {
        _refreshInFlight = null;
      });
  }
  return _refreshInFlight;
}

async function fetchAuth(path, opts = {}) {
  let resp = await fetch(path, { ...opts, credentials: 'same-origin' });
  if (resp.status === 401) {
    // Access token expired - try the refresh cookie before giving up. One
    // retry only; a second 401 means the refresh failed or the new session
    // is also rejected, so bounce to login.
    if (await _tryRefresh()) {
      resp = await fetch(path, { ...opts, credentials: 'same-origin' });
    }
  }
  if (resp.status === 401) {
    window.location = _loginUrlWithNext();
    return;
  }
  if (resp.status === 403) {
    // Peek at the body without consuming it, so callers can still read it if
    // they want to handle the error themselves.
    try {
      const clone = resp.clone();
      const body = await clone.json();
      if (body && body.detail === 'email_not_verified') {
        window.location = '/verify-pending';
        return;
      }
    } catch (_) {
      /* non-JSON body - fall through */
    }
  }
  return resp;
}

// A drawer that opens on its own entry (chat_drawer.html's
// data-signed-out) takes a visitor whose session went back there, never to
// /login: that visitor may be on a host the app's sign-in is not.
function reopenedSignedOut(el) {
  if (!el?.closest?.('[data-signed-out]')) return false;
  window.dispatchEvent(new CustomEvent('chat:signed-out'));
  return true;
}
window.reopenedSignedOut = reopenedSignedOut;

// If htmx gets a 401 from a protected endpoint, kick to /login. If it gets a
// 403 with `email_not_verified`, kick to /verify-pending so the user can
// resend the verification email.
document.addEventListener('htmx:responseError', (evt) => {
  const xhr = evt.detail.xhr;
  if (xhr.status === 401) {
    const from = evt.detail.elt;
    // Same refresh-first flow as fetchAuth. On success reload the page rather
    // than replaying the htmx request - the swap target may be mid-transition,
    // and a full reload re-renders the current URL with the fresh session.
    _tryRefresh().then((ok) => {
      if (ok) {
        window.location.reload();
      } else if (!reopenedSignedOut(from)) {
        window.location = _loginUrlWithNext();
      }
    });
    return;
  }
  if (xhr.status === 403) {
    try {
      const body = JSON.parse(xhr.responseText || '{}');
      if (body.detail === 'email_not_verified') {
        window.location = '/verify-pending';
      }
    } catch (_) {
      /* non-JSON body - leave as-is */
    }
  }
});

window.fetchAuth = fetchAuth;

// Auth page components. Each page's x-data names one of these; Alpine
// calls init() itself where a component defines one.
// Live streams (htmx SSE). An EventSource cannot refresh an expired session:
// once the access token lapses its reconnects are refused and a live page
// silently stops updating. On a stream error, probe the session through
// fetchAuth, which refreshes on 401 (or sends a dead session to /login); the
// SSE extension's next retry then connects. One probe per burst, since every
// retry fires an error of its own.
const STREAM_PROBE_INTERVAL_MS = 10000;
let _lastStreamProbe = 0;
document.addEventListener('htmx:sseError', () => {
  const now = Date.now();
  if (now - _lastStreamProbe < STREAM_PROBE_INTERVAL_MS) return;
  _lastStreamProbe = now;
  fetchAuth('/api/v1/auth/me').catch(() => {});
});

// The sign-in form's banners, by the query key the server redirects back
// with (``?registered=1``, ``?error=invalid``).
const SIGN_IN_BANNERS = {
  registered: 'Account created. Check your email to verify it.',
  verified: 'Email verified. Sign in to continue.',
  reset: 'Password updated. Sign in with your new password.',
};
const SIGN_IN_ERRORS = {
  invalid: 'Incorrect email or password.',
  disabled: 'This account has been disabled. Contact an administrator to restore access.',
  guest_limited: 'Too many guest sessions from here. Try again later.',
  guest_human: 'Could not start a guest session. Try again.',
  guest_closed: 'Guest sign-in is closed.',
};

document.addEventListener('alpine:init', () => {
  // Cloudflare Turnstile in front of guest sign-in, fetched only on a page
  // that carries the widget. Cloudflare serves it unversioned and asks it
  // never be hashed, so it is the one remote script without integrity.
  // Explicit mode lets htmx-swapped forms render a fresh widget from the same
  // load promise.
  const TURNSTILE_JS = 'https://challenges.cloudflare.com/turnstile/v0/api.js';
  let _turnstileReady = null;
  function _loadTurnstile() {
    if (window.turnstile) return Promise.resolve(window.turnstile);
    if (!_turnstileReady) {
      _turnstileReady = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = `${TURNSTILE_JS}?render=explicit`;
        script.async = true;
        script.dataset.turnstile = '';
        const fail = (message) => {
          _turnstileReady = null;
          script.remove();
          reject(new Error(message));
        };
        script.onload = () => (window.turnstile ? resolve(window.turnstile) : fail('turnstile missing'));
        script.onerror = () => fail('turnstile failed to load');
        document.head.appendChild(script);
      });
    }
    return _turnstileReady;
  }

  Alpine.data('humanCheck', () => ({
    init() {
      const el = this.$el;
      const buttons = el.closest('form')?.querySelectorAll('button[type="submit"], button:not([type])') || [];
      const setEnabled = (on) => {
        buttons.forEach((button) => { button.disabled = !on; });
      };
      setEnabled(false);
      _loadTurnstile()
        .then((turnstile) => {
          if (el.isConnected === false) return;
          turnstile.render(el, {
            sitekey: el.dataset.sitekey,
            theme: el.dataset.theme,
            appearance: el.dataset.appearance,
            callback: () => setEnabled(true),
            'expired-callback': () => setEnabled(false),
            'error-callback': () => setEnabled(false),
          });
        })
        .catch(() => setEnabled(true));
    },
  }));

  Alpine.data('loginForm', () => ({
      loading: false,
      error: '',
      success: '',

      init() {
        // Banner text is driven by the query string: the server-side handlers
        // redirect back here with a reason rather than rendering the message
        // themselves, so a refresh never re-posts the form.
        const p = new URLSearchParams(window.location.search);
        const shown = Object.keys(SIGN_IN_BANNERS).filter((key) => p.get(key));
        shown.forEach((key) => { this.success = SIGN_IN_BANNERS[key]; });
        const err = p.get('error');
        this.error = SIGN_IN_ERRORS[err] || '';
        // The form came back with a banner (why it refused, what just
        // happened): nothing to renew.
        if (!shown.length && !p.has('error')) _renewThenReturn();
      },
  }));

  Alpine.data('registerForm', () => ({
      loading: false,
      error: '',

      init() {
        const p = new URLSearchParams(window.location.search);
        const err = p.get('error');
        if (err === 'exists') {
          this.error = 'That email is already registered. Try signing in instead.';
        } else if (err === 'closed') {
          this.error = 'Signups are closed right now.';
        } else if (err === 'invalid') {
          this.error = 'Check the details and try again.';
        }
      },
  }));

  Alpine.data('forgotForm', () => ({
      loading: false,
      error: '',
      sent: '',

      async submit(form) {
        if (this.loading) return;
        this.loading = true;
        this.error = '';
        this.sent = '';
        try {
          await fetch('/api/v1/auth/password-reset/request', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            // Every named input of the form: the address, and the honeypot.
            body: JSON.stringify(Object.fromEntries(new FormData(form))),
          });
        } catch (_) {
          this.loading = false;
          this.error = 'Could not reach the server. Try again.';
          return;
        }
        this.loading = false;
        // Always the same answer, whether or not the address exists: telling
        // the difference would turn this form into an account-enumeration
        // oracle. The API is deliberately silent about it too.
        this.sent = 'If that email has an account, a reset link is on its way.';
      },
  }));

  Alpine.data('resetForm', () => ({
      loading: false,
      error: '',

      async submit() {
        if (this.loading) return;
        this.loading = true;
        this.error = '';
        const token = new URLSearchParams(window.location.search).get('token') || '';
        if (!token) {
          this.loading = false;
          this.error = 'This reset link is incomplete. Request a new one.';
          return;
        }
        const password = this.$el.querySelector('input[name=password]').value;
        let resp;
        try {
          resp = await fetch('/api/v1/auth/password-reset/confirm', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: token, new_password: password }),
          });
        } catch (_) {
          this.loading = false;
          this.error = 'Could not reach the server. Try again.';
          return;
        }
        if (resp.ok) {
          // Land on /login with the banner rather than rendering "done" here:
          // the next thing to do is sign in, so send them there.
          window.location = '/login?reset=1';
          return;
        }
        this.loading = false;
        this.error = 'That reset link has expired or already been used. Request a new one.';
      },
  }));

  Alpine.data('verifyEmail', () => ({
      state: 'working',
      error: '',

      async verify() {
        const token = new URLSearchParams(window.location.search).get('token') || '';
        if (!token) {
          this.state = 'failed';
          this.error = 'This verification link is incomplete.';
          return;
        }
        let resp;
        try {
          resp = await fetch('/api/v1/auth/verify-email', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: token }),
          });
        } catch (_) {
          this.state = 'failed';
          this.error = 'Could not reach the server. Try the link again.';
          return;
        }
        if (resp.ok) {
          this.state = 'ok';
          return;
        }
        this.state = 'failed';
        this.error = 'This link has expired or already been used.';
      },
  }));

  Alpine.data('verifyPending', () => ({
      loading: false,
      error: '',
      sent: '',

      async resend() {
        this.loading = true;
        this.error = '';
        this.sent = '';
        let resp;
        try {
          resp = await fetch('/api/v1/auth/resend-verification', {
            method: 'POST',
            credentials: 'same-origin',
          });
        } catch (_) {
          this.loading = false;
          this.error = 'Could not reach the server. Try again.';
          return;
        }
        this.loading = false;
        if (resp.ok) {
          this.sent = 'Sent. Check your inbox.';
          return;
        }
        this.error = 'Could not send right now. Try again shortly.';
      },
  }));
});
