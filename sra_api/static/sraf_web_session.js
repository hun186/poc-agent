/* Same-origin transport and storage for the SRAF account pages. */
(function () {
  'use strict';
  const key = 'sra_editor_token';
  const consentKey = 'sraf_http_consent';
  const plaintext = window.location.protocol === 'http:' &&
    !['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname.toLowerCase());
  let acknowledged = false;

  function read() {
    try { return window.localStorage.getItem(key) || ''; }
    catch (_) { return ''; }
  }
  function save(token) {
    try {
      if (token) window.localStorage.setItem(key, token);
      else window.localStorage.removeItem(key);
      return true;
    } catch (_) { return false; }
  }
  function clear(token) {
    if (read() === token) save('');
  }
  function canSend() {
    if (!plaintext || acknowledged) return true;
    try { return window.sessionStorage.getItem(consentKey) === 'yes'; }
    catch (_) { return false; }
  }
  function acknowledge() {
    acknowledged = true;
    try { window.sessionStorage.setItem(consentKey, 'yes'); } catch (_) {}
  }
  function forgetConsent() {
    acknowledged = false;
    try { window.sessionStorage.removeItem(consentKey); } catch (_) {}
  }
  async function request(path, options) {
    // Only relative local API paths may carry the shared account credential.
    if (!path.startsWith('/v1/') || path.includes('\\')) throw new Error('invalid_url');
    const bearer = options.headers?.Authorization;
    if (bearer && !canSend()) throw new Error('http_consent_required');
    const response = await fetch(path, {...options, credentials: 'omit', cache: 'no-store', redirect: 'error'});
    if (response.status === 401 && bearer?.startsWith('Bearer ')) {
      const token = bearer.slice(7);
      window.dispatchEvent(new CustomEvent('sraf-session-expired', {detail: token}));
    }
    return response;
  }
  window.SrafSession = {key, plaintext, read, save, clear, canSend, acknowledge, forgetConsent, request};
})();
