/* Explicit draft-only provisioning using existing RBAC APIs. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const PROFILE = {
  "format": "sql_rows",
  "source_timezone": "Asia/Taipei",
  "source_mode": "authoritative_snapshot",
  "mapping": {
    "external_item_id": {
      "source": "ITEMNO",
      "required": true,
      "transforms": [
        "trim",
        "to_text"
      ]
    },
    "title": {
      "source": "TITLE",
      "required": true,
      "transforms": [
        "trim",
        "normalize_whitespace"
      ]
    },
    "prompt_content": {
      "source": "CONTENT",
      "aliases": [
        "CONTENT "
      ],
      "required": true,
      "transforms": [
        "trim"
      ]
    },
    "source_updated_at": {
      "source": "UPDT",
      "required": true,
      "type": "datetime",
      "transforms": [
        "to_datetime"
      ]
    },
    "expires_at": {
      "source": "DeadlineDT",
      "required": false,
      "type": "datetime",
      "transforms": [
        "empty_to_null",
        "to_datetime"
      ]
    },
    "source_created_by": {
      "source": "CreateApeno",
      "required": false,
      "type": "int",
      "transforms": [
        "empty_to_null",
        "to_int"
      ]
    },
    "source_updated_by": {
      "source": "UpdateApeno",
      "required": false,
      "type": "int",
      "transforms": [
        "empty_to_null",
        "to_int"
      ]
    },
    "source_created_at": {
      "source": "CrtDT",
      "required": true,
      "type": "datetime",
      "transforms": [
        "to_datetime"
      ]
    }
  }
};
  const profilesPath = '/v1/requirement-import-profiles';
  const sourcesPath = '/v1/requirement-sources';
  const safeId = v => typeof v === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(v);
  const safeRef = v => /^[A-Za-z0-9_.-]{1,128}$/.test(v);
  const field = id => $(id).value.trim();
  const status = text => { $('sqlProvisionStatus').textContent = text; };
  let generation = 0, busy = false, loadedToken = null, profiles = [], sources = [], sourceReview = null;
  const shaOK = x => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x);
  const token = () => field('authToken');
  const hasProfile = id => profiles.some(p => p.profile_id === id);
  const hasEnabledSource = id => sources.some(s => s.source_id === id && s.enabled === true);
  const selectedDisabled = () => sources.find(s => s.source_id === field('sqlProvisionSource') && s.enabled === false);
  const reviewed = () => sourceReview && selectedDisabled() && sourceReview.source_id === field('sqlProvisionSource');
  function clearSourceReview() {
    sourceReview = null; $('sqlProvisionEnableConfirm').checked = false;
    $('sqlProvisionEnableDetail').textContent = '';
  }
  function controls() {
    const ready = !busy && loadedToken !== null && loadedToken === token();
    $('sqlProvisionLoad').disabled = busy;
    $('sqlProvisionCreateProfile').disabled = !ready;
    $('sqlProvisionDraft').disabled = !ready || !hasProfile(field('sqlProvisionProfile'));
    $('sqlProvisionCreateSource').disabled = !ready || !hasProfile(field('sqlProvisionProfile'));
    $('sqlProvisionUseSource').disabled = !ready || !hasEnabledSource(field('sqlProvisionSource'));
    $('sqlProvisionReviewSource').disabled = !ready || !selectedDisabled();
    $('sqlProvisionEnableConfirm').disabled = !ready || !reviewed();
    $('sqlProvisionEnableSource').disabled = !ready || !reviewed() || !$('sqlProvisionEnableConfirm').checked;
  }
  function options(id, rows, key, label) {
    const target = $(id);
    target.replaceChildren();
    const empty = document.createElement('option');
    empty.value = ''; empty.textContent = '請選擇'; target.appendChild(empty);
    for (const row of rows) {
      const option = document.createElement('option');
      option.value = row[key]; option.textContent = label(row); target.appendChild(option);
    }
    target.value = '';
  }
  function clearLists() {
    loadedToken = null; profiles = []; sources = []; clearSourceReview();
    options('sqlProvisionProfile', [], 'profile_id', () => '');
    options('sqlProvisionSource', [], 'source_id', () => '');
    controls();
  }
  function reset() {
    generation++;
    clearLists();
    for (const id of ['sqlProvisionProfileName','sqlProvisionSourceName','sqlProvisionConnection','sqlProvisionQuery']) $(id).value = '';
    status('驗證已變更，請重新讀取。已送出的操作不會因此取消。');
  }
  async function request(path, auth, method, body) {
    const opts = {method, headers: {Authorization: 'Bearer ' + auth},
      credentials: 'omit', cache: 'no-store', redirect: 'error'};
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body);
    }
    const response = await (window.SrafSession?.request ?? fetch)(path, opts);
    if (!response.ok) throw new Error('http_' + response.status);
    return response.json();
  }
  const current = (rev, auth) => rev === generation && auth === token();
  function validList(data, key) {
    if (!data || !Array.isArray(data.items) ||
        data.items.some(x => !x || !safeId(x[key])) ||
        new Set(data.items.map(x => x[key])).size !== data.items.length) throw new Error('invalid_list');
    return data.items;
  }
  async function load() {
    if (busy) return;
    clearLists();
    const auth = token(), rev = ++generation;
    if (!auth) { status('請輸入有權限的 Token。'); return; }
    busy = true; controls(); status('讀取中…');
    try {
      const p = await request(profilesPath, auth, 'GET');
      if (!current(rev, auth)) return;
      const s = await request(sourcesPath, auth, 'GET');
      if (!current(rev, auth)) return;
      profiles = validList(p, 'profile_id');
      sources = validList(s, 'source_id').filter(x =>
        x.source_type === 'sql_query' && x.source_mode === 'authoritative_snapshot');
      options('sqlProvisionProfile', profiles, 'profile_id', x => String(x.name ?? '') + ' / ' + x.profile_id + (x.enabled === true ? '（啟用）' : '（停用）'));
      options('sqlProvisionSource', sources, 'source_id', x => String(x.name ?? '') + ' / ' + x.source_id +
        (safeId(x.import_profile_id) ? ' / Profile: ' + x.import_profile_id : '') +
        (x.enabled === true ? '（啟用）' : x.enabled === false ? '（停用）' : '（狀態未知）'));
      loadedToken = auth;
      status('清單已讀取（含停用 SQL 來源）；如前次建立結果不明，請先比對名稱、ID 及 Profile，確認後再操作。');
    } catch (_) {
      if (current(rev, auth)) { clearLists(); status('無法讀取清單，未送出任何建立操作。'); }
    } finally { busy = false; controls(); }
  }
  async function create(kind) {
    if (busy || !loadedToken || loadedToken !== token()) return;
    const auth = loadedToken, rev = generation, pid = field('sqlProvisionProfile');
    let path, body, key, confirmText;
    if (kind === 'profile') {
      const name = field('sqlProvisionProfileName');
      if (!name || name.length > 240) { status('請輸入有效 Profile 名稱。'); return; }
      path = profilesPath; body = {name, description: '', enabled: false}; key = 'profile_id';
      confirmText = '建立停用 Profile：' + name + '？';
    } else if (kind === 'draft' && hasProfile(pid)) {
      path = profilesPath + '/' + encodeURIComponent(pid) + '/versions';
      body = {profile: PROFILE}; key = 'profile_version_id';
      confirmText = '為 ' + pid + ' 建立所示八欄對應草稿？不核准或改變 active version。';
    } else if (kind === 'source' && hasProfile(pid)) {
      const name = field('sqlProvisionSourceName'), connection = field('sqlProvisionConnection'), query = field('sqlProvisionQuery');
      if (!name || name.length > 240 || !safeRef(connection) || !safeRef(query)) {
        status('請輸入有效名稱及具名參照（非帳密或 SQL）。'); return;
      }
      path = sourcesPath; key = 'source_id';
      body = {name, source_type: 'sql_query', source_mode: 'authoritative_snapshot',
        source_config: {connection_ref: connection, query_ref: query}, import_profile_id: pid, enabled: false};
      confirmText = '建立停用 SQL 來源：' + name + '，Profile：' + pid + '，連線／查詢：' + connection + ' / ' + query + '？';
    } else return;
    if (!window.confirm(confirmText) || !current(rev, auth)) return;
    busy = true; clearLists(); status('送出中；請勿重送。');
    try {
      const result = await request(path, auth, 'POST', body);
      if (!current(rev, auth)) return;
      if (!result || !safeId(result[key]) ||
          (kind === 'draft' ? result.profile_id !== pid || result.status !== 'draft' :
            result.enabled !== false) ||
          (kind === 'source' && (result.import_profile_id !== pid || result.source_type !== 'sql_query'))) throw new Error('invalid_result');
      status('已建立：' + result[key] + '。尚未核准或啟用；請重新讀取清單。');
    } catch (_) {
      if (current(rev, auth)) status('無法確認建立結果；請先重新讀取清單查核，不自動重送。');
    } finally { busy = false; controls(); }
  }
  async function reviewSource() {
    const s = selectedDisabled();
    if (busy || !loadedToken || loadedToken !== token() || !s) return;
    const auth = loadedToken, rev = ++generation, id = s.source_id;
    clearSourceReview(); busy = true; controls(); status('讀取啟用資格中…');
    try {
      const x = await request(sourcesPath + '/' + encodeURIComponent(id) + '/enable-review', auth, 'GET');
      if (!current(rev, auth) || field('sqlProvisionSource') !== id) return;
      if (!x || x.source_id !== id || x.enabled !== false || x.source_type !== 'sql_query' ||
          x.source_mode !== 'authoritative_snapshot' || x.import_profile_id !== s.import_profile_id ||
          !safeId(x.import_profile_id) || !safeId(x.profile_version_id) || !shaOK(x.profile_sha256) ||
          !shaOK(x.review_sha256) || !x.source_config ||
          Object.keys(x.source_config).length !== 2 || typeof x.source_config.connection_ref !== 'string' ||
          typeof x.source_config.query_ref !== 'string' || !safeRef(x.source_config.connection_ref) ||
          !safeRef(x.source_config.query_ref) || !x.profile || x.profile.format !== 'sql_rows' ||
          x.profile.source_mode !== 'authoritative_snapshot' || !x.profile.mapping ||
          typeof x.profile.mapping !== 'object' || Array.isArray(x.profile.mapping)) throw new Error('invalid_review');
      sourceReview = x;
      $('sqlProvisionEnableDetail').textContent = JSON.stringify(x, null, 2);
      status('請審閱實際來源、具名設定及已核准 Profile；僅確認設定有效，未連線測試。');
    } catch (_) {
      if (current(rev, auth)) { clearSourceReview(); status('無法取得啟用資格；請確認 Profile、來源設定、權限及尚無 Set。'); }
    } finally { busy = false; controls(); }
  }
  async function enableSource() {
    if (busy || !loadedToken || loadedToken !== token() || !reviewed() || !$('sqlProvisionEnableConfirm').checked) return;
    const auth = loadedToken, rev = ++generation, x = sourceReview;
    busy = true; clearLists(); status('送出來源啟用；請勿重送。');
    try {
      const result = await request(sourcesPath + '/' + encodeURIComponent(x.source_id) + '/enable-reviewed', auth, 'POST', {review_sha256: x.review_sha256});
      if (!current(rev, auth)) return;
      if (!result || result.source_id !== x.source_id || result.import_profile_id !== x.import_profile_id ||
          result.profile_version_id !== x.profile_version_id || result.review_sha256 !== x.review_sha256 ||
          result.enabled !== true) throw new Error('invalid_result');
      status('已啟用來源；請重新讀取清單後帶入首次匯入。未執行匯入或排程。');
    } catch (_) {
      if (current(rev, auth)) status('無法確認來源啟用結果；請重新讀取清單查核，不自動重送。');
    } finally { busy = false; controls(); }
  }
  $('sqlProvisionReviewSource').addEventListener('click', reviewSource);
  $('sqlProvisionEnableConfirm').addEventListener('change', controls);
  $('sqlProvisionEnableSource').addEventListener('click', enableSource);
  $('sqlProvisionMapping').textContent = JSON.stringify(PROFILE, null, 2);
  $('sqlProvisionLoad').addEventListener('click', load);
  $('sqlProvisionCreateProfile').addEventListener('click', () => create('profile'));
  $('sqlProvisionDraft').addEventListener('click', () => create('draft'));
  $('sqlProvisionCreateSource').addEventListener('click', () => create('source'));
  $('sqlProvisionProfile').addEventListener('change', controls);
  $('sqlProvisionSource').addEventListener('change', () => { generation++; clearSourceReview(); controls(); });
  $('sqlProvisionUseSource').addEventListener('click', () => {
    const id = field('sqlProvisionSource');
    if (busy || !loadedToken || loadedToken !== token() || !hasEnabledSource(id)) return;
    const input = $('sqlSourceId');
    input.value = id;
    input.dispatchEvent(new Event('input'));
    input.focus();
    status('已帶入來源 ID，請使用下方預覽。');
  });
  $('authToken').addEventListener('input', reset);
  window.addEventListener('pagehide', reset);
  controls();
})();
