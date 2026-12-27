/* Verify the SRAF account before enabling owner-scoped controls. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const session = window.SrafSession;
  const input = $('authToken');
  const login = $('reportLoginLink');
  const logout = $('reportLogoutBtn');
  const requirementPage = Boolean($('loadTasks'));
  let generation = 0;
  function updateReportReturn() {
    if (requirementPage) return;
    const match = /^#job=([A-Za-z0-9_-]{1,128})$/.exec(window.location.hash);
    const next = match ? '/job=' + match[1] :
      window.location.hash === '#writing-profile' ? '/writing-profile' : '';
    login.href = '/editor#report-jobs' + next;
  }
  updateReportReturn();
  window.addEventListener('hashchange', updateReportReturn);

  function status(message) {
    $('reportAuthStatus').textContent = message;
    $('reportAuthStatus').hidden = !message;
  }
  function credential(value, role = '') {
    if (input.value === value && (input.dataset.role || '') === role) return;
    input.value = value;
    input.dataset.role = role;
    input.dispatchEvent(new Event('input'));
  }
  function signedOut(message) {
    credential('');
    $('reportAuthUser').textContent = '未登入';
    login.hidden = false;
    logout.hidden = true;
    status(message);
  }
  async function restore() {
    const run = ++generation;
    const token = session.read();
    signedOut('正在確認 SRAF 登入狀態…');
    if (!token || token.length > 4096) {
      if (token) session.clear(token);
      signedOut('請先使用 SRAF 帳號登入。');
      return;
    }
    if (!session.canSend()) {
      signedOut('此非本機 HTTP 連線未加密。請前往登入頁確認風險，或改用 HTTPS。');
      return;
    }
    login.hidden = true;
    $('reportAuthUser').textContent = '確認登入中…';
    const current = () => run === generation && session.read() === token;
    try {
      const response = await session.request('/v1/auth/me', {
        method: 'GET', headers: {Authorization: 'Bearer ' + token}
      });
      if (!current()) return;
      if (response.status === 401 || response.status === 403) {
        session.clear(token);
        session.forgetConsent();
        signedOut('登入已失效，請重新登入。');
        return;
      }
      if (!response.ok) throw new Error('session_unavailable');
      const {user} = await response.json();
      if (!current()) return;
      if (!user || typeof user.username !== 'string' || !user.username ||
          typeof user.role !== 'string' || !user.role) throw new Error('session_invalid');
      credential(token, user.role);
      $('reportAuthUser').textContent = '已登入：' + user.username + ' (' + user.role + ')';
      logout.hidden = false;
      status('');
      $(requirementPage ? 'loadTasks' : 'listJobsBtn').click();
      if (requirementPage) $('sourceBrowserLoad').click();
    } catch (_) {
      if (current()) signedOut('無法確認登入狀態，請重試或前往登入。');
    }
  }
  logout.addEventListener('click', async () => {
    const token = input.value;
    if (!token) return;
    const run = ++generation;
    session.clear(token);
    signedOut('正在登出 SRAF…');
    try {
      const response = await session.request('/v1/auth/logout', {
        method: 'POST', headers: {Authorization: 'Bearer ' + token}
      });
      if (run === generation) status(response.ok || response.status === 401 ? '已登出 SRAF。' :
        '已清除本機登入狀態，無法確認伺服器是否已撤銷憑證。');
    } catch (_) {
      if (run === generation) status('已清除本機登入狀態，無法確認伺服器是否已撤銷憑證。');
    } finally {
      if (run === generation) session.forgetConsent();
    }
  });
  window.addEventListener('sraf-session-expired', event => {
    if (input.value !== event.detail) return;
    ++generation;
    session.clear(event.detail);
    session.forgetConsent();
    signedOut('登入已失效，請重新登入。');
  });
  window.addEventListener('storage', event => {
    if (event.key === session.key || event.key === null) {
      session.forgetConsent();
      restore();
    }
  });
  window.addEventListener('pagehide', () => {
    ++generation;
    credential('');
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) restore();
  });
  restore();
})();
