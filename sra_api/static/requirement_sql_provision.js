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
  let generation = 0, busy = false, loadedToken = null, profiles = [], sources = [];
  const token = () => field('authToken');
  const hasProfile = id => profiles.some(p => p.profile_id === id);
  const hasEnabledSource = id => sources.some(s => s.source_id === id && s.enabled === true);
  function controls() {
    const ready = !busy && loadedToken !== null && loadedToken === token();
    $('sqlProvisionLoad').disabled = busy;
    $('sqlProvisionCreateProfile').disabled = !ready;
    $('sqlProvisionDraft').disabled = !ready || !hasProfile(field('sqlProvisionProfile'));
    $('sqlProvisionCreateSource').disabled = !ready || !hasProfile(field('sqlProvisionProfile'));
    $('sqlProvisionUseSource').disabled = !ready || !hasEnabledSource(field('sqlProvisionSource'));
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
    loadedToken = null; profiles = []; sources = [];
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
    const response = await fetch(path, opts);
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
  $('sqlProvisionMapping').textContent = JSON.stringify(PROFILE, null, 2);
  $('sqlProvisionLoad').addEventListener('click', load);
  $('sqlProvisionCreateProfile').addEventListener('click', () => create('profile'));
  $('sqlProvisionDraft').addEventListener('click', () => create('draft'));
  $('sqlProvisionCreateSource').addEventListener('click', () => create('source'));
  $('sqlProvisionProfile').addEventListener('change', controls);
  $('sqlProvisionSource').addEventListener('change', controls);
  $('sqlProvisionUseSource').addEventListener('click', () => {
    const id = field('sqlProvisionSource');
    if (busy || !loadedToken || loadedToken !== token() || !hasEnabledSource(id)) return;
    $('sqlSourceId').value = id;
    $('sqlSourceId').dispatchEvent(new Event('input'));
    status('已帶入來源 ID，請使用下方預覽。');
  });
  $('authToken').addEventListener('input', reset);
  window.addEventListener('pagehide', reset);
  controls();
})();
