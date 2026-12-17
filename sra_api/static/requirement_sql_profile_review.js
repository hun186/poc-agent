/* Explicit first approval of a persisted, digest-bound SQL Profile draft. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const path = '/v1/requirement-import-profiles';
  const idOK = x => typeof x === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(x);
  const shaOK = x => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x);
  const token = () => $('authToken').value.trim();
  const pid = () => $('sqlReviewProfile').value;
  const vid = () => $('sqlReviewVersion').value;
  let generation = 0, busy = false, auth = null, profiles = [], profile = null, versions = [], review = null;
  const status = text => { $('sqlReviewStatus').textContent = text; };
  const current = (g, t) => g === generation && t === token();
  const loaded = () => !busy && auth !== null && auth === token();
  const selectedProfile = () => profiles.some(x => x.profile_id === pid());
  const selectedVersion = () => profile && profile.profile_id === pid() && versions.some(x => x.profile_version_id === vid());
  const eligible = () => review && profile && profile.enabled === false &&
    profile.active_version_id === null && review.status === 'draft' &&
    review.profile_id === pid() && review.profile_version_id === vid();
  const enableEligible = () => review && profile && profile.enabled === false &&
    profile.active_version_id === vid() && review.status === 'approved' &&
    review.profile_id === pid() && review.profile_version_id === vid();
  function controls() {
    $('sqlReviewLoad').disabled = busy;
    $('sqlReviewVersions').disabled = !loaded() || !selectedProfile();
    $('sqlReviewRead').disabled = !loaded() || !selectedVersion();
    $('sqlReviewConfirm').disabled = !loaded() || !eligible();
    $('sqlReviewApprove').disabled = !loaded() || !eligible() || !$('sqlReviewConfirm').checked;
    $('sqlReviewEnableConfirm').disabled = !loaded() || !enableEligible();
    $('sqlReviewEnable').disabled = !loaded() || !enableEligible() || !$('sqlReviewEnableConfirm').checked;
  }
  function options(id, rows, key, label) {
    const el = $(id); el.replaceChildren();
    const empty = document.createElement('option'); empty.value = ''; empty.textContent = '請選擇'; el.appendChild(empty);
    for (const row of rows) {
      const option = document.createElement('option');
      option.value = row[key]; option.textContent = label(row); el.appendChild(option);
    }
    el.value = '';
  }
  function clearReview() {
    review = null;
    $('sqlReviewConfirm').checked = false;
    $('sqlReviewEnableConfirm').checked = false;
    $('sqlReviewDetail').hidden = true;
    $('sqlReviewMetadata').textContent = '';
    $('sqlReviewDocument').textContent = '';
  }
  function clearVersions() {
    profile = null; versions = []; clearReview();
    options('sqlReviewVersion', [], 'profile_version_id', () => '');
  }
  function clearAll() {
    auth = null; profiles = []; clearVersions();
    options('sqlReviewProfile', [], 'profile_id', () => '');
  }
  function reset() {
    generation++; clearAll(); controls();
    status('驗證已變更；請重新讀取。已送出的操作不會因此取消。');
  }
  async function request(url, t, method, body) {
    const opts = {method, headers: {Authorization: 'Bearer ' + t}, credentials: 'omit', cache: 'no-store', redirect: 'error'};
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body);
    }
    const r = await (window.SrafSession?.request ?? fetch)(url, opts);
    if (!r.ok) throw new Error('http_' + r.status);
    return r.json();
  }
  function validList(rows, key) {
    if (!Array.isArray(rows) || rows.some(x => !x || !idOK(x[key])) ||
        new Set(rows.map(x => x[key])).size !== rows.length) throw new Error('invalid_list');
    return rows;
  }
  async function loadProfiles() {
    if (busy) return;
    clearAll(); const t = token(), g = ++generation;
    if (!t) { controls(); status('請輸入有權限的 Token。'); return; }
    busy = true; controls(); status('讀取中…');
    try {
      const r = await request(path, t, 'GET');
      if (!current(g, t)) return;
      profiles = validList(r.items, 'profile_id');
      options('sqlReviewProfile', profiles, 'profile_id', x => String(x.name ?? '') + ' / ' + x.profile_id);
      auth = t; status('請選擇 Profile，再讀取版本。');
    } catch (_) { if (current(g, t)) { clearAll(); status('無法讀取 Profile。'); } }
    finally { busy = false; controls(); }
  }
  async function loadVersions() {
    if (!loaded() || !selectedProfile()) return;
    const t = auth, p = pid(), g = ++generation;
    clearVersions(); busy = true; controls(); status('讀取版本中…');
    try {
      const r = await request(path + '/' + encodeURIComponent(p), t, 'GET');
      if (!current(g, t) || pid() !== p) return;
      if (!r || r.profile_id !== p) throw new Error('invalid_profile');
      const list = validList(r.versions, 'profile_version_id');
      versions = list.filter(x => x.profile_id === p && x.format === 'sql_rows' &&
        x.source_mode === 'authoritative_snapshot' && Number.isSafeInteger(x.version_number) &&
        x.version_number > 0 && shaOK(x.profile_sha256));
      profile = r;
      options('sqlReviewVersion', versions, 'profile_version_id', x => 'v' + x.version_number + ' / ' + x.status + ' / ' + x.profile_version_id);
      status('請選擇實際版本，已核准版本亦可查閱。');
    } catch (_) { if (current(g, t)) { clearVersions(); status('無法讀取版本。'); } }
    finally { busy = false; controls(); }
  }
  async function readVersion() {
    if (!loaded() || !selectedVersion()) return;
    const p = pid(), v = vid(), t = auth, g = ++generation;
    const selected = versions.find(x => x.profile_version_id === v);
    clearReview(); busy = true; controls(); status('讀取實際版本中…');
    try {
      const r = await request(path + '/' + encodeURIComponent(p) + '/versions/' + encodeURIComponent(v) + '/review', t, 'GET');
      if (!current(g, t) || p !== pid() || v !== vid()) return;
      if (!r || r.profile_id !== p || r.profile_version_id !== v || r.version_number !== selected.version_number ||
          r.profile_sha256 !== selected.profile_sha256 || r.status !== selected.status ||
          !r.profile || r.profile.format !== 'sql_rows' || r.profile.source_mode !== 'authoritative_snapshot' ||
          !r.profile.mapping || typeof r.profile.mapping !== 'object' || Array.isArray(r.profile.mapping)) throw new Error('invalid_review');
      review = r;
      $('sqlReviewMetadata').textContent = JSON.stringify({
        profile_id: p, profile_version_id: v, version_number: r.version_number, profile_sha256: r.profile_sha256,
        status: r.status, enabled: profile.enabled, active_version_id: profile.active_version_id
      }, null, 2);
      $('sqlReviewDocument').textContent = JSON.stringify(r.profile, null, 2);
      $('sqlReviewDetail').hidden = false;
      status(eligible() ? '請審閱實際版本內容，再明確確認核准。' : enableEligible() ? '已核准的 Active Version；請另行確認是否啟用 Profile。' : '目前僅供查閱，不符合核准或啟用資格。');
    } catch (_) { if (current(g, t)) { clearReview(); status('版本不符或無法讀取，請重新讀取版本清單。'); } }
    finally { busy = false; controls(); }
  }
  async function approve() {
    if (!loaded() || !eligible() || !$('sqlReviewConfirm').checked) return;
    const p = pid(), v = vid(), t = auth, digest = review.profile_sha256, number = review.version_number;
    const g = ++generation;
    busy = true; clearAll(); controls(); status('送出核准；請勿重送。');
    try {
      const r = await request(path + '/' + encodeURIComponent(p) + '/versions/' + encodeURIComponent(v) + '/approve-reviewed', t, 'POST', {profile_sha256: digest});
      if (!current(g, t)) return;
      if (!r || r.profile_id !== p || r.profile_version_id !== v || r.version_number !== number ||
          r.profile_sha256 !== digest || r.status !== 'approved' || r.active_version_id !== v || r.enabled !== false) throw new Error('invalid_result');
      status('已核准 ' + v + '，Profile 仍停用。請重新讀取清單確認。');
    } catch (_) {
      if (current(g, t)) status('無法確認核准結果；請重新讀取 Profile 及版本查核，不自動重送。');
    } finally { busy = false; controls(); }
  }
  async function enable() {
    if (!loaded() || !enableEligible() || !$('sqlReviewEnableConfirm').checked) return;
    const p = pid(), v = vid(), t = auth, digest = review.profile_sha256, number = review.version_number;
    const g = ++generation;
    busy = true; clearAll(); controls(); status('送出 Profile 啟用；請勿重送。');
    try {
      const r = await request(path + '/' + encodeURIComponent(p) + '/versions/' + encodeURIComponent(v) + '/enable-reviewed', t, 'POST', {profile_sha256: digest});
      if (!current(g, t)) return;
      if (!r || r.profile_id !== p || r.profile_version_id !== v || r.version_number !== number ||
          r.profile_sha256 !== digest || r.status !== 'approved' || r.active_version_id !== v || r.enabled !== true) throw new Error('invalid_result');
      status('已啟用 Profile ' + p + '；未啟用 SQL 來源或排程。請重新讀取清單確認。');
    } catch (_) {
      if (current(g, t)) status('無法確認啟用結果；請重新讀取 Profile 及版本查核，不自動重送。');
    } finally { busy = false; controls(); }
  }
  $('sqlReviewEnableConfirm').addEventListener('change', controls);
  $('sqlReviewEnable').addEventListener('click', enable);
  $('sqlReviewLoad').addEventListener('click', loadProfiles);
  $('sqlReviewProfile').addEventListener('change', () => { generation++; clearVersions(); controls(); status('請重新讀取所選 Profile 的版本。'); });
  $('sqlReviewVersions').addEventListener('click', loadVersions);
  $('sqlReviewVersion').addEventListener('change', () => { generation++; clearReview(); controls(); status('請讀取所選版本的實際內容。'); });
  $('sqlReviewRead').addEventListener('click', readVersion);
  $('sqlReviewConfirm').addEventListener('change', controls);
  $('sqlReviewApprove').addEventListener('click', approve);
  $('authToken').addEventListener('input', reset);
  window.addEventListener('pagehide', reset);
  controls();
})();
