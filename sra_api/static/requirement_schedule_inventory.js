/* Explicit read-only schedule inventory, independent of Product task writes. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const LIMIT = 20, base = '/v1/requirement-schedules';
  const safeId = x => typeof x === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(x);
  const shaOK = x => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x);
  const token = () => $('authToken').value.trim();
  const filters = () => ({enabled: $('scheduleFilterEnabled').value, set: $('scheduleFilterSet').value.trim()});
  const text = x => x === null || x === undefined || x === '' ? '—' : String(x);
  const triageMessages = new Map([
    ['deadline_review','核對要項期限；不可沿用已到期工作直接重送。'],
    ['policy_skip','依既有選取策略略過，不是失敗。'],
    ['artifact_recorded','已記錄完成及成果證據；仍須驗檔。'],
    ['authorization_review','核對原服務身分及授權；未確認前勿重送。'],
    ['identity_contract_review','核對原 Handoff 身分與契約；保留原始證據。'],
    ['artifact_review','核對原遠端成果及檔案發佈／完整性；勿重複產製。'],
    ['original_handoff_review','先查核原 Handoff 與遠端工作；不可假定未執行。'],
    ['remote_failure_review','核對原遠端失敗證據與原因；另行裁定後續操作。'],
    ['persistence_review','核對控制資料庫與交易結果；不可直接重送。'],
    ['observe_existing_work','既有 Worker 可能仍負責此工作；查核原狀態，不重送。'],
    ['snapshot_review','核對來源匯入與 Active Snapshot；不可使用空白或舊快照取代。'],
    ['inspect_failed_items','查看失敗、到期及需復原的要項；不要整批重送。'],
    ['inspect_recorded_results','查看成果紀錄並另行驗檔。'],
    ['no_selectable_items','本次沒有符合期限與策略的要項，未建立報告。'],
    ['manual_evidence_review','狀態或證據不足；人工核對原工作，不重送。']
  ]);
  const triageText = x => triageMessages.get(x) || triageMessages.get('manual_evidence_review');
  const status = x => { $('scheduleMessage').textContent = x; };
  let generation = 0, busy = false, auth = null, filter = null, offset = 0, rows = [], selected = null, versions = [], runOffset = 0, runs = [], runLoaded = false, batch = null, itemOffset = 0, items = [], itemLoaded = false;
  const ready = () => !busy && auth !== null && auth === token();
  const current = (g, t) => g === generation && t === token();
  const versionId = () => $('scheduleVersion').value;
  const selectedVersion = () => versions.find(x => x.schedule_version_id === versionId());
  function controls() {
    $('scheduleLoad').disabled = busy;
    $('schedulePrev').disabled = !ready() || offset === 0;
    $('scheduleNext').disabled = !ready() || rows.length < LIMIT;
    $('scheduleReadVersion').disabled = !ready() || !selected || !selectedVersion();
    $('scheduleLoadRuns').disabled = !ready() || !selected;
    $('scheduleRunPrev').disabled = !ready() || !selected || !runLoaded || runOffset === 0;
    $('scheduleRunNext').disabled = !ready() || !selected || !runLoaded || runs.length < LIMIT;
    $('scheduleItemLoad').disabled = !ready() || !selected || !batch;
    $('scheduleItemPrev').disabled = !ready() || !batch || !itemLoaded || itemOffset === 0;
    $('scheduleItemNext').disabled = !ready() || !batch || !itemLoaded || items.length < LIMIT;
  }
  function clearItems() {
    itemOffset = 0; items = []; itemLoaded = false;
    $('scheduleItemRows').replaceChildren(); $('scheduleItemPage').textContent = '第 1 頁';
  }
  function clearBatch() {
    batch = null; clearItems(); $('scheduleBatchDetail').hidden = true; $('scheduleBatchSummary').textContent = ''; $('scheduleBatchTriage').textContent = '';
  }
  function clearRuns() {
    clearBatch();
    runOffset = 0; runs = []; runLoaded = false;
    $('scheduleRunRows').replaceChildren(); $('scheduleRunPage').textContent = '第 1 頁';
  }
  function clearDetail() {
    selected = null; versions = []; clearRuns();
    $('scheduleDetails').hidden = true;
    $('scheduleMetadata').textContent = ''; $('scheduleVersionDetail').textContent = '';
    const sel = $('scheduleVersion'); sel.replaceChildren();
    const option = document.createElement('option'); option.value = ''; option.textContent = '請選擇';
    sel.appendChild(option); sel.value = '';
  }
  function reset() {
    generation++; auth = null; filter = null; offset = 0; rows = [];
    $('scheduleRows').replaceChildren(); $('schedulePage').textContent = '第 1 頁';
    clearDetail(); controls(); status('驗證或篩選已變更，請重新讀取。');
  }
  async function request(url, t) {
    const r = await fetch(url, {method: 'GET', headers: {Authorization: 'Bearer ' + t},
      credentials: 'omit', cache: 'no-store', redirect: 'error'});
    if (!r.ok) throw new Error('http_' + r.status);
    return r.json();
  }
  function pageItems(x, expectedOffset, key) {
    if (!x || x.limit !== LIMIT || x.offset !== expectedOffset || !Array.isArray(x.items) ||
        x.items.length > LIMIT || x.items.some(v => !v || !safeId(v[key])) ||
        new Set(x.items.map(v => v[key])).size !== x.items.length) throw new Error('invalid_page');
    return x.items;
  }
  function table(id, data, columns, onSelect) {
    const target = $(id); target.replaceChildren();
    if (!data.length) {
      const tr = document.createElement('tr'), td = document.createElement('td');
      td.colSpan = columns.length + (onSelect ? 1 : 0); td.textContent = '此頁沒有資料';
      tr.appendChild(td); target.appendChild(tr); return;
    }
    for (const row of data) {
      const tr = document.createElement('tr');
      for (const col of columns) {
        const td = document.createElement('td'); td.textContent = text(col(row)); tr.appendChild(td);
      }
      if (onSelect) {
        const td = document.createElement('td'), button = document.createElement('button');
        button.type = 'button'; button.textContent = '查看';
        button.addEventListener('click', () => onSelect(row)); td.appendChild(button); tr.appendChild(td);
      }
      target.appendChild(tr);
    }
  }
  function scheduleFields(row) {
    return {schedule_id: row.schedule_id, name: row.name, requirement_set_id: row.requirement_set_id,
      enabled: row.enabled, active_version_id: row.active_version_id, next_run_at: row.next_run_at};
  }
  async function loadSchedules(nextOffset = 0) {
    if (busy) return;
    const t = token(), q = filters();
    if (!t || !['', 'true', 'false'].includes(q.enabled) || (q.set && !safeId(q.set))) {
      reset(); status('請輸入有效 Token 及 Set ID。'); return;
    }
    const g = ++generation;
    auth = null; filter = null; rows = []; clearDetail(); $('scheduleRows').replaceChildren();
    busy = true; controls(); status('讀取排程中…');
    try {
      let url = base + '?limit=' + LIMIT + '&offset=' + nextOffset;
      if (q.enabled) url += '&enabled=' + q.enabled;
      if (q.set) url += '&requirement_set_id=' + encodeURIComponent(q.set);
      const r = await request(url, t);
      if (!current(g,t)) return;
      const list = pageItems(r, nextOffset, 'schedule_id');
      if (list.some(x => !safeId(x.requirement_set_id) || typeof x.enabled !== 'boolean' ||
          (q.enabled && x.enabled !== (q.enabled === 'true')) || (q.set && x.requirement_set_id !== q.set))) throw new Error('invalid_scope');
      auth = t; filter = q; offset = nextOffset; rows = list;
      table('scheduleRows', rows, [x => text(x.name) + ' / ' + x.schedule_id, x => x.requirement_set_id,
        x => x.enabled ? '已啟用' : '停用', x => x.active_version_id, x => x.next_run_at], openSchedule);
      $('schedulePage').textContent = '第 ' + (offset/LIMIT + 1) + ' 頁';
      status('排程清單已讀取；尚未驗證 Worker 或實際執行能力。');
    } catch (_) { if (current(g,t)) status('無法讀取排程清單，未執行寫入。'); }
    finally { busy = false; controls(); }
  }
  async function openSchedule(row) {
    if (!ready() || !rows.includes(row)) return;
    const t = auth, g = ++generation, id = row.schedule_id;
    clearDetail(); busy = true; controls(); status('讀取排程詳細…');
    try {
      const r = await request(base + '/' + encodeURIComponent(id), t);
      if (!current(g,t)) return;
      if (!r || r.schedule_id !== id || r.requirement_set_id !== row.requirement_set_id ||
          typeof r.enabled !== 'boolean' || !Array.isArray(r.versions) ||
          r.versions.some(v => !v || !safeId(v.schedule_version_id) ||
            !Number.isSafeInteger(v.version_number) || v.version_number < 1 || !shaOK(v.config_sha256)) ||
          new Set(r.versions.map(v => v.schedule_version_id)).size !== r.versions.length) throw new Error('invalid_detail');
      selected = r; versions = r.versions;
      $('scheduleMetadata').textContent = JSON.stringify(scheduleFields(r), null, 2);
      for (const v of versions) {
        const option = document.createElement('option'); option.value = v.schedule_version_id;
        option.textContent = 'v' + v.version_number + ' / ' + text(v.status) + ' / ' + v.schedule_version_id +
          (v.schedule_version_id === r.active_version_id ? '（Active）' : '');
        $('scheduleVersion').appendChild(option);
      }
      $('scheduleDetails').hidden = false; status('排程詳細已讀取；可另行查看實際版本與批次。');
    } catch (_) { if (current(g,t)) {clearDetail(); status('無法確認排程詳細，請重新讀取。');} }
    finally { busy = false; controls(); }
  }
  async function readVersion() {
    const v = selectedVersion();
    if (!ready() || !selected || !v) return;
    const id = selected.schedule_id, vid = v.schedule_version_id, t = auth, g = ++generation;
    $('scheduleVersionDetail').textContent = ''; busy = true; controls();
    try {
      const r = await request(base + '/' + encodeURIComponent(id) + '/versions/' + encodeURIComponent(vid), t);
      if (!current(g,t) || !selected || selected.schedule_id !== id || versionId() !== vid) return;
      if (!r || r.schedule_id !== id || r.schedule_version_id !== vid || r.version_number !== v.version_number ||
          r.config_sha256 !== v.config_sha256 || r.status !== v.status || typeof r.timezone !== 'string' ||
          typeof r.model !== 'string' || !r.recurrence || typeof r.recurrence !== 'object' || Array.isArray(r.recurrence) ||
          !['all_active','new_or_changed','changed_only'].includes(r.run_policy)) throw new Error('version_changed');
      $('scheduleVersionDetail').textContent = JSON.stringify({schedule_version_id:vid, version_number:r.version_number,
        status:r.status, config_sha256:r.config_sha256, timezone:r.timezone, recurrence:r.recurrence, run_policy:r.run_policy, model:r.model}, null, 2);
      status('已讀取實際保存的排程版本設定。');
    } catch (_) { if (current(g,t)) status('版本已變更或無法讀取，請重新查看排程詳細。'); }
    finally { busy = false; controls(); }
  }
  async function loadRuns(nextOffset = 0) {
    if (!ready() || !selected) return;
    const id = selected.schedule_id, t = auth, g = ++generation;
    clearRuns(); busy = true; controls(); status('讀取批次中…');
    try {
      const r = await request(base + '/' + encodeURIComponent(id) + '/runs?limit=' + LIMIT + '&offset=' + nextOffset, t);
      if (!current(g,t) || !selected || selected.schedule_id !== id) return;
      const list = pageItems(r, nextOffset, 'batch_run_id');
      if (list.some(x => x.schedule_id !== id)) throw new Error('invalid_scope');
      runs = list; runOffset = nextOffset; runLoaded = true;
      table('scheduleRunRows', runs, [x => x.batch_run_id, x => x.state,
        x => text(x.trigger_type) + ' / ' + text(x.scheduled_for),
        x => text(x.selected_count) + ' / ' + text(x.skipped_count),
        x => text(x.success_count) + ' / ' + text(x.failure_count), x => x.error_code], openBatch);
      $('scheduleRunPage').textContent = '第 ' + (runOffset/LIMIT + 1) + ' 頁';
      status('批次狀態已讀取；僅代表 API 回報。');
    } catch (_) { if (current(g,t)) status('無法讀取所選排程批次。'); }
    finally { busy = false; controls(); }
  }
  async function openBatch(row) {
    if (!ready() || !selected || !runs.includes(row)) return;
    const id = selected.schedule_id, bid = row.batch_run_id, t = auth, g = ++generation;
    clearBatch(); busy = true; controls();
    try {
      const x = await request(base + '/' + encodeURIComponent(id) + '/runs/' + encodeURIComponent(bid) + '/summary', t);
      if (!current(g,t) || !selected || selected.schedule_id !== id) return;
      if (!x || x.schedule_id !== id || x.batch_run_id !== bid || typeof x.state !== 'string') throw new Error('scope');
      batch = x;
      const fields = ['batch_run_id','schedule_id','schedule_version_id','snapshot_id','trigger_type','scheduled_for','state',
        'eligible_count','missing_deadline_count','expired_count','selected_count','skipped_count','success_count','failure_count','error_code','deadline_elapsed_during_execution',
        'created_at','materialized_at','handoff_started_at','handed_off_at','reconciled_at','completed_at'];
      $('scheduleBatchSummary').textContent = JSON.stringify(Object.fromEntries(fields.map(k => [k,x[k]??null])),null,2);
      $('scheduleBatchTriage').textContent = triageText(x.operator_triage);
      $('scheduleBatchDetail').hidden = false; status('已讀取批次摘要，可另行讀取要項狀態。');
    } catch (_) { if (current(g,t)) {clearBatch(); status('無法確認批次摘要。');} }
    finally {busy = false; controls();}
  }
  async function loadItems(nextOffset = 0) {
    if (!ready() || !selected || !batch) return;
    const id = selected.schedule_id, bid = batch.batch_run_id, t = auth, g = ++generation;
    clearItems(); busy = true; controls();
    try {
      const x = await request(base + '/' + encodeURIComponent(id) + '/runs/' + encodeURIComponent(bid) + '/items?limit=' + LIMIT + '&offset=' + nextOffset,t);
      if (!current(g,t) || !selected || selected.schedule_id !== id || !batch || batch.batch_run_id !== bid) return;
      if (!x || x.schedule_id !== id || x.batch_run_id !== bid) throw new Error('scope');
      const list = pageItems(x,nextOffset,'run_item_id');
      if (list.some(v => !safeId(v.requirement_id) || !safeId(v.requirement_version_id) || typeof v.artifact_evidence_recorded !== 'boolean')) throw new Error('item');
      items = list; itemOffset = nextOffset; itemLoaded = true;
      table('scheduleItemRows',items,[v => v.run_item_id + ' / ' + v.requirement_id + ' / ' + text(v.requirement_version_number) + ' / ' + v.requirement_version_id,
        v => text(v.selection_status) + ' / ' + ({missing_deadline:'未設定期限',expired_at_selection:'選取時已到期'}[v.selection_reason] || text(v.selection_reason)),
        v => text(v.execution_state) + ' / ' + text(v.remote_job_state),
        v => text(v.error_code) + (v.expired_at_selection===true?' / 選取時到期':'') + (v.expired_before_handoff===true?' / 派工前到期':'') + (v.deadline_elapsed_during_execution===true?' / 執行中到期':''),
        v => v.artifact_evidence_recorded?'有紀錄（未驗檔）':'無紀錄', v => triageText(v.operator_triage)]);
      $('scheduleItemPage').textContent = '第 ' + (itemOffset/LIMIT+1) + ' 頁';
      status('已讀取要項狀態，未執行復原或重送。');
    } catch (_) { if (current(g,t)) status('無法讀取此批次要項。'); }
    finally {busy = false; controls();}
  }
  $('scheduleItemLoad').addEventListener('click', () => loadItems());
  $('scheduleItemPrev').addEventListener('click', () => {if (ready() && batch && itemLoaded && itemOffset>0) return loadItems(itemOffset-LIMIT);});
  $('scheduleItemNext').addEventListener('click', () => {if (ready() && batch && itemLoaded && items.length===LIMIT) return loadItems(itemOffset+LIMIT);});
  $('scheduleLoad').addEventListener('click', () => loadSchedules());
  $('schedulePrev').addEventListener('click', () => { if (ready() && offset > 0) return loadSchedules(offset-LIMIT); });
  $('scheduleNext').addEventListener('click', () => { if (ready() && rows.length === LIMIT) return loadSchedules(offset+LIMIT); });
  $('scheduleReadVersion').addEventListener('click', readVersion);
  $('scheduleVersion').addEventListener('change', () => { generation++; $('scheduleVersionDetail').textContent = ''; controls(); });
  $('scheduleLoadRuns').addEventListener('click', () => loadRuns());
  $('scheduleRunPrev').addEventListener('click', () => { if (ready() && runLoaded && runOffset > 0) return loadRuns(runOffset-LIMIT); });
  $('scheduleRunNext').addEventListener('click', () => { if (ready() && runLoaded && runs.length === LIMIT) return loadRuns(runOffset+LIMIT); });
  $('scheduleFilterEnabled').addEventListener('change', reset);
  $('scheduleFilterSet').addEventListener('input', reset);
  $('authToken').addEventListener('input', reset); window.addEventListener('pagehide', reset);
  controls();
})();
