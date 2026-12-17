/* SQL first import: explicit review, one commit, never store credentials. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const safeId = id => typeof id === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(id);
  const digest = v => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
  let revision = 0, reviewed = null, busy = false;
  const note = value => { $('sqlSetupMessage').textContent = value; };
  function controls() {
    $('sqlPreviewBtn').disabled = busy;
    $('sqlConfirm').disabled = busy || !reviewed;
    $('sqlCommitBtn').disabled = busy || !reviewed || !$('sqlConfirm').checked;
  }
  function reset() {
    revision++;
    reviewed = null;
    $('sqlConfirm').checked = false;
    $('sqlSetupResult').hidden = true;
    $('sqlSetupSummary').replaceChildren();
    $('sqlSetupRows').replaceChildren();
    $('sqlCommitResult').hidden = true;
    $('sqlCommitResult').replaceChildren();
    controls();
  }
  function showFields(id, fields) {
    const target = $(id);
    target.replaceChildren();
    for (const [key, value] of fields) {
      const dt = document.createElement('dt'), dd = document.createElement('dd');
      dt.textContent = key;
      dd.textContent = String(value ?? '—');
      target.appendChild(dt);
      target.appendChild(dd);
    }
    target.hidden = false;
  }
  async function request(path, token, method, body) {
    const options = {method, headers: {Authorization: 'Bearer ' + token},
      credentials: 'omit', cache: 'no-store', redirect: 'error'};
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await (window.SrafSession?.request ?? fetch)(path, options);
    if (!response.ok) throw new Error('http_' + response.status);
    return response.json();
  }
  const matches = (rev, id, token) => rev === revision &&
    $('sqlSourceId').value.trim() === id && $('authToken').value.trim() === token;
  const sourcePath = id => '/v1/requirement-sources/' + encodeURIComponent(id);
  function validCount(n) { return Number.isSafeInteger(n) && n >= 0; }
  function showRows(rows) {
    const body = $('sqlSetupRows');
    for (const row of rows.slice(0, 100)) {
      const tr = document.createElement('tr');
      for (const value of [row.external_item_id, row.classification]) {
        const td = document.createElement('td');
        td.textContent = String(value ?? '—');
        tr.appendChild(td);
      }
      body.appendChild(tr);
    }
  }
  async function preview() {
    if (busy) return;
    reset();
    const id = $('sqlSourceId').value.trim(), token = $('authToken').value.trim();
    if (!safeId(id) || !token) { note('請輸入有效來源 ID 及有權限的 Token。'); return; }
    const rev = revision;
    busy = true; controls(); note('讀取來源及預覽中…');
    try {
      const source = await request(sourcePath(id), token, 'GET');
      if (!matches(rev, id, token)) return;
      if (!source || source.source_id !== id || source.source_type !== 'sql_query' ||
          source.source_mode !== 'authoritative_snapshot' || source.enabled !== true) {
        throw new Error('source_invalid');
      }
      const result = await request(sourcePath(id) + '/preview', token, 'POST');
      if (!matches(rev, id, token)) return;
      if (!result || result.source_id !== id || !safeId(result.profile_version_id) ||
          !digest(result.profile_sha256) || !digest(result.source_config_sha256) ||
          !digest(result.source_sha256) || !validCount(result.row_count) ||
          !validCount(result.accepted_count) || !validCount(result.rejected_count) ||
          typeof result.has_errors !== 'boolean' || !Array.isArray(result.classifications)) {
        throw new Error('invalid_contract');
      }
      showFields('sqlSetupSummary', [
        ['來源', source.name], ['來源 ID', id], ['Profile Version', result.profile_version_id],
        ['讀取筆數', result.row_count], ['接受', result.accepted_count],
        ['拒絕／診斷', result.rejected_count], ['資料雜湊', result.source_sha256],
        ['是否有錯誤', result.has_errors ? '是' : '否']
      ]);
      showRows(result.classifications);
      $('sqlSetupResult').hidden = false;
      if (result.row_count > 0 && result.row_count === result.accepted_count &&
          result.rejected_count === 0 && result.has_errors === false &&
          result.classifications.length === result.accepted_count &&
          result.classifications.every(row => row.classification === 'new')) {
        reviewed = {id, token, rev, payload: {
          profile_version_id: result.profile_version_id, profile_sha256: result.profile_sha256,
          source_sha256: result.source_sha256, source_config_sha256: result.source_config_sha256
        }};
        note('預覽完成；請確認後才建立首次快照。');
      } else {
        note('預覽有異常、零筆或非首次資料；不允許首次匯入。');
      }
    } catch (error) {
      if (matches(rev, id, token)) note('無法完成預覽，請確認來源已啟用、Profile 與權限正確。未執行匯入。');
    } finally { busy = false; controls(); }
  }
  async function commit() {
    if (busy || !reviewed || !$('sqlConfirm').checked) return;
    const {id, token, rev, payload} = reviewed;
    if (!matches(rev, id, token)) { reset(); return; }
    // Consume review immediately: never auto retry, even after ambiguous failure.
    reviewed = null; $('sqlConfirm').checked = false; busy = true; controls();
    note('首次匯入送出中；請勿重送…');
    try {
      const result = await request(sourcePath(id) + '/first-sql-import', token, 'POST', payload);
      if (!matches(rev, id, token)) return;
      if (!result || result.status !== 'committed' || !safeId(result.snapshot_id) ||
          !safeId(result.import_run_id) || !validCount(result.accepted_count) ||
          result.accepted_count === 0 || result.rejected_count !== 0) {
        throw new Error('invalid_contract');
      }
      showFields('sqlCommitResult', [['匯入 ID', result.import_run_id],
        ['快照 ID', result.snapshot_id], ['接受筆數', result.accepted_count]]);
      note('首次快照建立成功；尚未建立或啟用排程。');
    } catch (error) {
      if (matches(rev, id, token)) note('未能確認首次匯入成功（可能已有快照或預覽已變更）；請先查核匯入紀錄及快照，再重新預覽。未自動重送。');
    } finally { busy = false; controls(); }
  }
  $('sqlPreviewBtn').addEventListener('click', preview);
  $('sqlCommitBtn').addEventListener('click', commit);
  $('sqlConfirm').addEventListener('change', controls);
  $('sqlClearBtn').addEventListener('click', () => { reset(); $('sqlSourceId').value = ''; note('已清除。已送出的匯入不會因此取消。'); });
  $('sqlSourceId').addEventListener('input', () => { reset(); note('來源已變更，請重新預覽。已送出的匯入不會因此取消。'); });
  $('authToken').addEventListener('input', () => { reset(); $('sqlSourceId').value = ''; note('Token 已變更，請重新預覽。已送出的匯入不會因此取消。'); });
  window.addEventListener('pagehide', () => { reset(); $('sqlSourceId').value = ''; });
  controls();
})();
