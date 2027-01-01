/* Same-origin transport and storage for the SRAF account pages. */
(function () {
  'use strict';
  const key = 'sra_editor_token';
  const consentKey = 'sraf_http_consent';
  const trustedLanHttp = /* deployment policy */ false;
  const plaintext = window.location.protocol === 'http:' &&
    !trustedLanHttp &&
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
  function newRequestNonce() {
    // randomUUID requires a secure context; getRandomValues also works on
    // trusted LAN HTTP. This helper does not grant permission to send.
    try {
      const uuid = window.crypto?.randomUUID?.();
      if (uuid && /^[a-f0-9-]{36}$/i.test(uuid)) return uuid;
    } catch (_) {}
    try {
      const bytes = window.crypto.getRandomValues(new Uint8Array(16));
      return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
    } catch (_) { return null; }
  }
  async function responseError(response) {
    const error = new Error('http_' + response.status);
    error.status = response.status;
    try { error.code = (await response.json()).detail?.code; } catch (_) {}
    return error;
  }
  function requirementUnavailable(error) {
    if (error?.status !== 503) return '';
    return ({
      requirement_pipeline_disabled: '要項 SQL 尚未設定。',
      requirement_pipeline_unavailable: '要項 SQL 目前無法使用。',
      requirement_scheduler_disabled: '報告排程尚未設定。',
      requirement_scheduler_unavailable: '報告排程目前無法使用，請稍後重新讀取。',
      requirement_product_disabled: '要項任務尚未設定。',
      requirement_dependency_unavailable: '要項任務目前無法使用。'
    })[error.code] || '';
  }
  window.SrafSession = {key, plaintext, read, save, clear, canSend, acknowledge, forgetConsent, request,
    newRequestNonce, responseError, requirementUnavailable};
})();
