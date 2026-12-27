/* Explicit read-only schedule inventory, independent of Product task writes. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const LIMIT = 20, base = '/v1/requirement-schedules';
  const safeId = x => typeof x === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(x);
  const shaOK = x => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x);
  const token = () => $('authToken').value.trim();
  const filters = () => ({search: $('scheduleSearch').value.trim(),enabled: $('scheduleFilterEnabled').value, set: $('scheduleFilterSet').value.trim()});
  const text = x => x === null || x === undefined || x === '' ? '—' : String(x);
  const local = window.scheduleLocal = (value, zone) => {
    if (!value) return '—';
    try {
      return new Intl.DateTimeFormat('sv-SE', {timeZone:zone || 'Asia/Taipei',year:'numeric',
        month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
        .format(new Date(value)) + '（' + (zone || 'Asia/Taipei') + '）';
    } catch { return '時間或時區無法辨識'; }
  };
  const state = window.scheduleState = key => ({
    completed:'已完成',completed_with_failures:'部分失敗',failed:'失敗',running:'執行中',
    recovery_required:'需人工確認',blocked_no_snapshot:'缺少要項資料',handoff_pending:'等待派工',
    pending:'等待中',submitting:'送出中',reconciling:'核對成果中',expired:'已到期',
    scheduled:'自動排程',manual:'手動',selected:'已選取',skipped:'略過',not_selected:'未執行',
    all_active:'所有有效要項',changed_only:'僅變更',new_or_changed:'新增或變更',
    unchanged_since_success:'上次成功後未變更',unchanged_since_seen:'上次檢視後未變更',
    missing_deadline:'未設定期限',expired_at_selection:'選取時已到期',no_selectable_items:'沒有符合要項',
    cancelled:'已取消',queued:'已排隊',succeeded:'成功',active:'使用中',disabled:'已停用',
    draft:'草稿',approved:'已核准',enabled:'已啟用',one_time:'單次',once:'單次',recurring:'循環'
  })[key] || (key ? '待確認（見進階詳情）' : '—');
  function cadence(row) {
    const r = row.recurrence;
    if (!r) return '未設定或無法確認';
    const prefix = {daily:'每日',weekly:'每週' + r.weekdays?.map(n=>' 一二三四五六日'[n]).join('、'),
      monthly:'每月 ' + r.day + ' 日'}[r.kind];
    return (prefix ? prefix + ' ' + r.local_time : '固定間隔') + '（' + row.timezone + '）';
  }
  function button(cell,label,action) {
    const b = document.createElement('button');
    if (label === '停用') b.className = 'stop';
    b.type = 'button'; b.textContent = label;
    b.addEventListener('click',action);
    cell.appendChild(b);
  }
  function actions(cell,row) {
    button(cell,'查看執行紀錄',async () => {
      await openSchedule(row);
      if (ready() && selected?.schedule_id === row.schedule_id) {
        await loadRuns();
        if (ready() && runs.length) await showBatch(runs[0]);
      }
    });
    if ($('workspaceSchedulesPanel').hidden || row.product_owned || row.source_type !== 'sql_query' || !safeId(row.source_id)) return;
    const role = $('authToken').dataset.role;
    if (row.enabled && role === 'superuser') button(cell,'停用',async () => {
      await openSchedule(row);
      if (!ready() || selected?.schedule_id !== row.schedule_id) return;
      $('maintenance').open = true;
      $('scheduleMaintainRead').click();
    });
    if (row.enabled || !['superuser','db_operator'].includes(role)) return;
    const edit = editing => {
      if (!ready() || !rows.includes(row)) return;
      window.dispatchEvent(new CustomEvent('sraf-open-schedule-wizard',{detail:{
        sourceId:row.source_id,setId:row.requirement_set_id,scheduleId:row.schedule_id,edit:editing
      }}));
    };
    button(cell,'編輯',()=>edit(true));
    if (role === 'superuser' && row.latest_status)
      button(cell,row.latest_status === 'draft' ? '審閱草稿' : '啟用',()=>edit(false));
  }
  async function showBatch(row) {
    await openBatch(row);
    if (ready() && batch?.batch_run_id === row.batch_run_id) await loadItems();
  }
  async function download(item) {
    if (!ready() || !selected || !batch || !items.includes(item) || item.word_status !== 'word_available') return;
    const t = auth, g = generation;
    const url = base + '/' + encodeURIComponent(selected.schedule_id) + '/runs/' + encodeURIComponent(batch.batch_run_id) +
      '/items/' + encodeURIComponent(item.run_item_id) + '/word';
    const feedback = $('scheduleWordMessage');
    busy = true; controls(); feedback.textContent = '正在驗證 Word 檔案…';
    try {
      const response = await (window.SrafSession?.request ?? fetch)(url,{headers:{Authorization:'Bearer '+t},
        credentials:'omit',cache:'no-store',redirect:'error'});
      if (!response.ok) throw await window.SrafSession.responseError(response);
      if (!response.headers.get('content-type')?.includes('wordprocessingml.document')) throw new Error('invalid_word');
      const blob = await response.blob();
      if (!current(g,t)) return;
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = (item.external_item_id || '排程報告').replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').slice(0,120) + '.docx';
      link.click(); setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      feedback.textContent = '已開始下載 Word。';
    } catch (error) {
      if (current(g,t)) feedback.textContent = [401,403].includes(error.status) ? '目前帳號沒有下載權限。' :
        wordLabels.get(error.code) || window.SrafSession?.requirementUnavailable?.(error) || '目前無法下載 Word。';
    } finally {
      busy = false; controls();
    }
  }
  const wordLabels = new Map([
    ['word_not_produced','未產出'], ['word_forbidden','無下載權限'],
    ['word_artifact_missing','找不到 Word 檔案'], ['word_artifact_invalid','Word 檔案異常'],
    ['word_unavailable','Word 暫時無法使用'], ['schedule_word_not_found','找不到這筆排程報告']
  ]);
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
  const readFailure = (error, fallback) => window.SrafSession?.requirementUnavailable?.(error) || fallback;
  let generation = 0, busy = false, auth = null, filter = null, offset = 0, rows = [], selected = null, versions = [], runOffset = 0, runs = [], runLoaded = false, batch = null, itemOffset = 0, items = [], itemLoaded = false;
  const ready = () => !busy && auth !== null && auth === token();
  const current = (g, t) => g === generation && t === token();
  const versionId = () => $('scheduleVersion').value;
  const selectedVersion = () => versions.find(x => x.schedule_version_id === versionId());
  let reloadPending = false;
  function controls() {
    if (!busy && reloadPending) {
      reloadPending = false;
      return loadSchedules();
    }
    for (const control of $('manager').querySelectorAll?.('tbody button') || []) control.disabled = busy;
    $('scheduleLoad').disabled = busy;
    $('newSchedule').disabled = !ready();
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
    $('itemTechnical').textContent = ''; itemOffset = 0; items = []; itemLoaded = false;
    $('scheduleWordMessage').textContent = '';
    $('scheduleItemRows').replaceChildren(); $('scheduleItemPage').textContent = '第 1 頁';
  }
  function clearBatch() {
    batch = null; clearItems(); $('scheduleBatchDetail').hidden = true; $('batchTechnical').open = false;
    $('scheduleBatchSummary').textContent = ''; $('scheduleBatchTriage').textContent = '';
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
    $('selectedTitle').textContent = $('batchResult').textContent = '';
    $('scheduleRows').replaceChildren(); $('schedulePage').textContent = '第 1 頁';
    clearDetail(); controls(); status('驗證或篩選已變更，請重新讀取。');
  }
  async function request(url, t) {
    const r = await (window.SrafSession?.request ?? fetch)(url, {method: 'GET', headers: {Authorization: 'Bearer ' + t},
      credentials: 'omit', cache: 'no-store', redirect: 'error'});
    if (!r.ok) throw (window.SrafSession?.responseError ? await window.SrafSession.responseError(r) : new Error('http_' + r.status));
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
      columns.forEach((col, index) => {
        const td = document.createElement('td');
        if (id === 'scheduleItemRows' && index === 2 && row.word_status === 'word_available')
          button(td,'下載 Word',()=>download(row));
        else td.textContent = text(col(row));
        tr.appendChild(td);
      });
      if (onSelect) {
        const td = document.createElement('td'), button = document.createElement('button');
        button.type = 'button'; button.textContent = '查看';
        button.addEventListener('click', () => onSelect(row)); td.appendChild(button);
        if (id === 'scheduleRows') actions(td,row);
        tr.appendChild(td);
      }
      if (id === 'scheduleRows') tr.className = row.enabled ? 'enabled' : 'inactive';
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
      reset(); status('請先登入並確認篩選條件。'); return;
    }
    const g = ++generation;
    auth = null; filter = null; rows = []; clearDetail(); $('scheduleRows').replaceChildren();
    busy = true; controls(); status('讀取排程中…');
    try {
      let url = base + '?overview=true&limit=' + LIMIT + '&offset=' + nextOffset;
      if (q.search) url += '&search=' + encodeURIComponent(q.search);
      if (q.enabled) url += '&enabled=' + q.enabled;
      if (q.set) url += '&requirement_set_id=' + encodeURIComponent(q.set);
      const r = await request(url, t);
      if (!current(g,t)) return;
      const list = pageItems(r, nextOffset, 'schedule_id');
      if (list.some(x => !safeId(x.requirement_set_id) || typeof x.enabled !== 'boolean' ||
          (q.enabled && x.enabled !== (q.enabled === 'true')) || (q.set && x.requirement_set_id !== q.set))) throw new Error('invalid_scope');
      auth = t; filter = q; offset = nextOffset; rows = list;
      table('scheduleRows', rows, [x => x.name, x => (x.package_name || '未知') +
        (x.product_owned ? '（任務）' : x.source_type === 'sql_query' ? '（SQL）' : x.source_type === 'manual_upload' ? '（檔案）' : '（來源未知）'),
        x => x.enabled ? '已啟用' : x.active_version_id ?
          '未啟用' + (x.latest_status === 'draft' ? '・有草稿待核准' : '') :
          x.latest_status === 'draft' ? '待核准' : '草稿',
        cadence, x => local(x.next_run_at,x.timezone), x => (x.last_state ? state(x.last_state) : '尚無批次') + (x.in_progress ? '・仍有批次進行中' : '')], openSchedule);
      $('schedulePage').textContent = '第 ' + (offset/LIMIT + 1) + ' 頁';
      status(rows.length ? '' :
        offset ? '本頁沒有排程，請回上一頁。' : q.enabled === 'true' ? '此範圍沒有已啟用排程。' : '此範圍尚無排程。');
    } catch (error) { if (current(g,t)) status(readFailure(error,
      /http_40[13]/.test(error.message) ? '請登入或確認排程查閱權限。' : '無法讀取排程清單。')); }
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
      $('selectedTitle').textContent = r.name + (r.enabled ? '・已啟用，修改前請先停用' : '・目前未啟用');
      $('scheduleTechnical').open = $('maintenance').open = false;
      $('maintenance').hidden = !['db_operator','superuser'].includes($('authToken').dataset.role);
      selected = r; versions = r.versions;
      $('scheduleMetadata').textContent = JSON.stringify(scheduleFields(r), null, 2);
      for (const v of versions) {
        const option = document.createElement('option'); option.value = v.schedule_version_id;
        option.textContent = '第 ' + v.version_number + ' 版・' + state(v.status) +
          (v.schedule_version_id === r.active_version_id ? '（使用中）' : '');
        $('scheduleVersion').appendChild(option);
      }
      $('scheduleDetails').hidden = false; status('排程詳細已讀取。'); $('selectedTitle').scrollIntoView?.();
    } catch (error) { if (current(g,t)) {clearDetail(); status(readFailure(error,'無法確認排程詳細，請重新讀取。'));} }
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
  const zone = run => versions.find(v=>v.schedule_version_id === run.schedule_version_id)?.timezone;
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
      table('scheduleRunRows', runs, [x => local(x.created_at,zone(x)), x => state(x.state),
        x => state(x.trigger_type) + ' / ' + local(x.scheduled_for,zone(x)),
        x => text(x.selected_count) + ' / ' + text(x.skipped_count),
        x => text(x.success_count) + ' / ' + text(x.failure_count)], showBatch);
      $('scheduleRunPage').textContent = '第 ' + (runOffset/LIMIT + 1) + ' 頁';
      status('批次狀態已讀取；僅代表 API 回報。');
    } catch (error) { if (current(g,t)) status(readFailure(error,'無法讀取所選排程批次。')); }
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
      $('batchResult').textContent = state(x.state) + '｜完成時間 ' + local(x.completed_at,zone(x)) +
        '｜成功 ' + text(x.success_count) + '｜略過 ' + text(x.skipped_count) + '｜失敗 ' + text(x.failure_count);
      const fields = ['batch_run_id','schedule_id','schedule_version_id','snapshot_id','trigger_type','scheduled_for','state',
        'eligible_count','missing_deadline_count','expired_count','selected_count','skipped_count','success_count','failure_count','error_code','deadline_elapsed_during_execution',
        'created_at','materialized_at','handoff_started_at','handed_off_at','reconciled_at','completed_at'];
      $('scheduleBatchSummary').textContent = JSON.stringify(Object.fromEntries(fields.map(k => [k,x[k]??null])),null,2);
      $('scheduleBatchTriage').textContent = triageText(x.operator_triage);
      $('scheduleBatchDetail').hidden = false; status('已讀取批次摘要，可另行讀取要項狀態。');
    } catch (error) { if (current(g,t)) {clearBatch(); status(readFailure(error,'無法確認批次摘要。'));} }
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
      $('itemTechnical').textContent = JSON.stringify(items.map(item => ({...item, 處置指引: triageText(item.operator_triage)})),null,2);
      table('scheduleItemRows',items,[v => [v.title,v.external_item_id].filter(Boolean).join(' ／ ') || '名稱未提供',
        v => v.selection_status === 'skipped' ? '略過・' + state(v.selection_reason) : state(v.execution_state),
        v => v.word_status === 'word_available' ? '' : wordLabels.get(v.word_status) || '狀態未確認']);
      $('scheduleItemPage').textContent = '第 ' + (itemOffset/LIMIT+1) + ' 頁';
      status('');
    } catch (error) { if (current(g,t)) status(readFailure(error,'無法讀取此批次要項。')); }
    finally {busy = false; controls();}
  }
  for (const tab of ['workspaceSchedules','workspaceRuns']) $(tab).addEventListener('click', () => {
    const history = tab === 'workspaceRuns';
    $(tab+'Panel').prepend($('manager'));
    $('manager').hidden = false;
    $('scheduleFilterSet').dispatchEvent?.(new Event('input'));
    $('editor').hidden = true;
    $('newSchedule').hidden = history || !['db_operator','superuser'].includes($('authToken').dataset.role);
    $('scheduleSearch').value = $('scheduleFilterEnabled').value = $('scheduleFilterSet').value = '';
    window.dispatchEvent(new CustomEvent('sraf-close-editor'));
    reset();
    if (busy) reloadPending = true; else loadSchedules();
  });
  window.addEventListener('sraf-maintained',async event=>{
    const t = token();
    await loadSchedules();
    if (ready() && t === auth) status(event.detail);
  });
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
  $('scheduleSearch').addEventListener('input',reset);
  $('scheduleSearch').addEventListener('keydown',event=>{if(event.key==='Enter' && !event.isComposing) loadSchedules();});
  $('scheduleFilterEnabled').addEventListener('change', reset);
  $('scheduleFilterSet').addEventListener('input', reset);
  $('authToken').addEventListener('input', reset); window.addEventListener('pagehide', reset);
  controls();
})();
