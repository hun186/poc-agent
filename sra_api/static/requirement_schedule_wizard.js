/* Reviewed SQL schedule setup. Only an explicit confirmation can send a mutation. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const schedulesPath = '/v1/requirement-schedules';
  const setsPath = '/v1/requirement-sets';
  const sourcesPath = '/v1/requirement-sources';
  const idOK = id => typeof id === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(id);
  const shaOK = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  const refOK = value => typeof value === 'string' && /^[A-Za-z0-9_.-]{1,128}$/.test(value);
  const policies = {all_active:'所有有效要項', new_or_changed:'新增或變更', changed_only:'僅變更'};
  const blockedCode = 'schedule_common_instruction_worker_unverified';
  const refreshReasons = {
    schedule_refresh_not_configured:'API 尚未設定每次執行前重新讀取 SQL。',
    schedule_refresh_config_invalid:'API 的 SQL 刷新設定不完整或無效。',
    schedule_refresh_worker_unverified:'無法核對本機受管理 Schedule Worker 的 SQL 刷新啟動模式。'
  };
  const messages = {
    ...refreshReasons,
    [blockedCode]:'含共同指令的版本目前僅能保存草稿。部署端尚無法證明所有執行程序及回滾版本均會套用指令。',
    schedule_draft_name_exists:'此要項包已有同名排程。請重新讀取並接續該排程。',
    schedule_draft_set_changed:'來源或有效快照已變更，請重新讀取並核對要項。',
    schedule_draft_version_changed:'排程或版本基準已變更，請重新讀取。',
    schedule_approval_changed:'核准所依據的版本已變更，請重新讀取。',
    schedule_enable_changed:'啟用所依據的設定已變更，請重新讀取。',
    schedule_enable_ineligible:'目前的來源、快照、資料對應或已核准版本未通過啟用審閱。',
    schedule_enable_registry_invalid:'無法核對 SQL 來源的具名查詢與連線設定。',
    requirement_product_owned_schedule:'此排程由 Product 管理，請從原任務操作。',
    requirement_product_owned_source:'此來源屬於 Product 任務，請從原任務操作。',
    timezone_invalid:'時區無效，請使用有效的 IANA 時區，例如 Asia/Taipei。',
    http_403:'此帳號沒有執行此操作的權限。',
    http_503:'排程或要項服務目前無法使用。',
    requirement_scheduler_disabled:'報告排程尚未設定。',
    requirement_scheduler_unavailable:'報告排程目前無法使用。',
    requirement_pipeline_disabled:'要項 SQL 尚未設定。',
    requirement_pipeline_unavailable:'要項 SQL 目前無法使用。',
    drift:'來源、快照、版本或回讀結果已變更，請重新核對。'
  };
  const controls = {
    create:['建立排程草稿','我已核對要項快照及名稱，同意建立排程草稿。'],
    draft:['保存版本草稿','我已核對要項快照、執行設定及共同指令，同意保存草稿。'],
    approve:['核准所審閱版本','我已核對要項快照、草稿及目前使用版本，同意核准；排程仍停用。'],
    enable:['啟用自動排程','我已核對啟用審閱內容及所有排程 Worker 的 SQL 刷新模式，同意啟用。']
  };
  const PAGE = 10;
  const token = () => $('authToken').value.trim();
  const role = () => $('authToken').dataset.role;
  const operator = () => ['db_operator','superuser'].includes(role());
  const admin = () => role() === 'superuser';
  const note = text => { $('swStatus').textContent = text; };
  const path = (base, id) => base + '/' + encodeURIComponent(id);
  const fail = (code = 'drift') => { throw new Error(code); };
  let generation = 0, busy = false, packageView = null, schedule = null;
  let active = null, latest = null, review = null, editing = false, offset = 0;
  let desiredSchedule = '', pendingName = '';

  function option(value, label) {
    const node = document.createElement('option');
    node.value = value;
    node.textContent = label;
    return node;
  }
  function details(id, fields) {
    const target = $(id);
    target.replaceChildren();
    const extra = document.createElement('details');
    const label = document.createElement('summary');
    label.textContent = '進階詳情';
    extra.append(label);
    for (const [key, value] of fields) {
      const dt = document.createElement('dt'), dd = document.createElement('dd');
      dt.textContent = key;
      dd.textContent = String(value ?? '—');
      (/版本|schema|SHA|代碼|有效快照|識別碼|UTC/.test(key) ? extra : target).append(dt, dd);

    }
    if (extra.children.length > 1) target.append(extra);
  }
  async function request(ctx, url, body) {
    if (ctx.generation !== generation || ctx.token !== token()) fail('session_changed');
    const options = {method:body === undefined ? 'GET' : 'POST',
      headers:{Authorization:'Bearer '+ctx.token}, credentials:'omit', cache:'no-store', redirect:'error'};
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await window.SrafSession.request(url, options);
    if (ctx.generation !== generation || ctx.token !== token()) fail('session_changed');
    let result;
    try { result = await response.json(); }
    catch (_) { fail('http_' + response.status); }
    if (ctx.generation !== generation || ctx.token !== token()) fail('session_changed');
    if (!response.ok) fail(result?.detail?.code || 'http_' + response.status);
    return result;
  }
  function list(response, key) {
    const rows = response?.items;
    if (!Array.isArray(rows) || rows.some(row => !idOK(row?.[key])) ||
        new Set(rows.map(row => row[key])).size !== rows.length) fail();
    return rows;
  }
  function eligibleSource(source) {
    return source?.source_type === 'sql_query' &&
      source.source_mode === 'authoritative_snapshot' && source.enabled === true;
  }
  function trimInstruction(value) {
    return value.replace(/^[\t\r\n\p{Z}]+|[\t\r\n\p{Z}]+$/gu, '') || null;
  }
  function validInstruction(value) {
    return Array.from(value).length <= 2000 &&
      !/[\p{Cc}\p{Cs}]/u.test(value.replace(/[\t\r\n]/g, ''));
  }
  function draftConfig() {
    const model = $('swModel').value.trim(), timezone = $('swTimezone').value.trim();
    const run_policy = $('swPolicy').value, kind = $('swKind').value;
    const common_instruction = $('swInstruction').value;
    let time = $('swTime').value;
    if (!model || !timezone || !Object.hasOwn(policies, run_policy) || !validInstruction(common_instruction) ||
        !/^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/.test(time)) return null;
    if (time.length === 5) time += ':00';
    const recurrence = {kind, local_time:time};
    if (kind === 'weekly') {
      recurrence.weekdays = Array.from($('swWeekly').querySelectorAll('input:checked'), input => Number(input.value));
      if (!recurrence.weekdays.length) return null;
    } else if (kind === 'monthly') {
      recurrence.day = Number($('swMonthDay').value);
      recurrence.invalid_day = 'last_day';
      if (!Number.isInteger(recurrence.day) || recurrence.day < 1 || recurrence.day > 31) return null;
    } else if (kind !== 'daily') return null;
    return {timezone, recurrence, run_policy, model, common_instruction};
  }
  function sameRecurrence(left, right) {
    return left && right && Object.keys(left).length === Object.keys(right).length &&
      Object.entries(left).every(([key, value]) => JSON.stringify(value) === JSON.stringify(right[key]));
  }
  function sameConfig(left, right) {
    return left.timezone === right.timezone && left.model === right.model &&
      left.run_policy === right.run_policy && sameRecurrence(left.recurrence, right.recurrence);
  }
  function step() {
    if (!packageView?.items.length || !operator()) return null;
    if (!schedule) return 'create';
    if (schedule.enabled) return null;
    if (editing || !latest) return 'draft';
    if (!admin() || latest.config_schema_version !== 1 || latest.activation_blocked_reason !== null) return null;
    if (latest.status === 'draft') return 'approve';
    if (review && review.selection_counts.selected_count > 0) return 'enable';
    return null;
  }
  function renderControls() {
    const action = step();
    const name = $('swName').value.trim();
    const duplicate = action === 'create' && packageView.schedules.some(value => value.name === name);
    const valid = action && !(action === 'create' && (!name || duplicate)) &&
      !(action === 'draft' && !draftConfig());
    $('backSchedules').disabled = busy;
    $('swRead').disabled = busy || !token();
    $('swSource').disabled = busy || $('swSource').options.length < 2;
    $('swSchedule').disabled = busy || !packageView;
    $('swNameSection').hidden = action !== 'create';
    $('swConfig').hidden = action !== 'draft';
    for (const input of $('swConfig').querySelectorAll('input, select, textarea')) input.disabled = busy;
    $('swName').disabled = busy;
    $('swNewVersion').hidden = !packageView?.items.length || !operator() || !latest || schedule.enabled || editing;
    $('swNewVersion').disabled = busy;
    $('swWeekly').hidden = $('swKind').value !== 'weekly';
    $('swMonthly').hidden = $('swKind').value !== 'monthly';
    const instruction = $('swInstruction').value;
    $('swInstructionLength').textContent = Array.from(instruction).length + ' / 2000 字元' +
      (validInstruction(instruction) ? '' : '，請縮短內容或移除無效控制字元。');
    $('swAction').hidden = !action;
    $('swConfirmText').textContent = action ? controls[action][1] : '';
    $('swCommit').textContent = action ? controls[action][0] : '';
    $('swConfirm').disabled = busy || !valid;
    $('swCommit').disabled = busy || !valid || !$('swConfirm').checked;
  }
  function renderItems() {
    if (!packageView) return;
    const items = packageView.items;
    const input = $('swInstruction').value;
    const configuring = !$('swConfig').hidden;
    const instruction = configuring
      ? (validInstruction(input) ? trimInstruction(input) : null)
      : latest?.common_instruction;
    $('swComposedHeading').hidden = !instruction;
    $('swContentTitle').textContent = '檢視要項快照（' + items.length + ' 筆）';
    $('swPreviewNote').textContent = instruction
      ? '合成預覽尚未執行。後續執行依最新 SQL 刷新結果、要項期限與選取策略決定。'
      : '此為所審閱快照。後續執行依最新 SQL 刷新結果、要項期限與選取策略決定。';
    const selection = configuring ? null : review || latest?.selection;
    const local = value => window.scheduleLocal(value, configuring ? $('swTimezone').value : latest?.timezone);
    const evaluation = selection ? Date.parse(selection.selection_at) : Date.now();
    const deadlineStatus = item => item.expires_at == null ? '未設定，排除循環派工' :
      !Number.isFinite(Date.parse(item.expires_at)) ? '期限無法辨識' :
      Date.parse(item.expires_at) <= evaluation ? '已到期，排除循環派工' : '符合期限';
    const missing = selection?.selection_counts.missing_deadline_count ?? items.filter(item => item.expires_at == null).length;
    const expired = selection?.selection_counts.expired_count ?? items.filter(item => item.expires_at != null && Date.parse(item.expires_at) <= evaluation).length;
    const eligible = selection?.selection_counts.eligible_count ?? items.filter(item => item.expires_at != null && Date.parse(item.expires_at) > evaluation).length;
    $('swDeadlineCounts').textContent = '符合期限 '+eligible+'｜未設定 '+missing+'｜已到期 '+expired+'｜'+
      (selection ? '策略選取 '+selection.selection_counts.selected_count+'（'+local(selection.selection_at)+'）' :
        '以目前時間檢視；選取筆數以伺服器啟用審閱為準。');
    $('swDeadlineCounts').textContent += ' 缺少期限的要項暫不提供例外派工。';
    if (review && !configuring) $('enableSummary').textContent =
      '預計執行 ' + local(review.selection_at) + '｜預計產出 ' + review.selection_counts.selected_count +
      ' 份報告｜符合期限 ' + eligible + '｜缺少期限 ' + missing + '｜已到期 ' + expired +
      '｜' + latest.model + '｜' + policies[latest.run_policy] + '。執行前刷新 SQL，實際份數可能變動。';
    $('swItems').replaceChildren();
    for (const item of items.slice(offset, offset + PAGE)) {
      const row = document.createElement('tr');
      const values = [item.title + '\n' + item.external_item_id + '\n期限：' + (item.expires_at ? local(item.expires_at) : '未設定') + '\n' + deadlineStatus(item),
        item.prompt_content];
      if (instruction) values.push(instruction + '\n\n' + item.prompt_content);
      for (const value of values) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.appendChild(cell);
      }
      $('swItems').appendChild(row);
    }
    $('swPage').textContent = items.length ? (offset + 1) + '–' + Math.min(offset + PAGE, items.length) + ' / ' + items.length : '0 筆';
    $('swPrev').disabled = offset === 0;
    $('swNext').disabled = offset + PAGE >= items.length;
  }
  function versionLabel(value) {
    const status = {draft:'草稿',approved:'已核准',retired:'已退役'}[value.status];
    return '第 ' + value.version_number + ' 版（' + status + '）';
  }
  function versionDetails(id, value) {
    const recurrence = value.recurrence;
    const days = ['一','二','三','四','五','六','日'];
    const cadence = {
      daily:() => '每日 ' + recurrence.local_time,
      weekly:() => '每週' + recurrence.weekdays.map(day => days[day - 1]).join('、') + ' ' + recurrence.local_time,
      monthly:() => '每月 ' + recurrence.day + ' 日 ' + recurrence.local_time + '（短月份於最後一天執行）',
      interval:() => '固定間隔：' + recurrence.every + ({minutes:' 分鐘',hours:' 小時',days:' 天'}[recurrence.unit]) +
        '，基準時間 ' + window.scheduleLocal(recurrence.anchor_at,value.timezone)
    };
    const technical = [['版本識別碼',value.schedule_version_id], ['設定 schema',value.config_schema_version],
      ['設定 SHA-256',value.config_sha256], ['啟用阻擋代碼',value.activation_blocked_reason ?? '無']];
    const summary = [['版本',versionLabel(value)], ['報告服務',value.model], ['時區',value.timezone],
      ['週期',cadence[recurrence.kind]?.() ?? JSON.stringify(recurrence)], ['要項選取策略',policies[value.run_policy]],
      ['共同前置指令原文',value.common_instruction ?? '未設定']];
    details(id, id === 'swActiveDetails' ? [...summary, ...technical] : summary);
    if (id === 'swVersionDetails') details('swVersionIdentity',technical);
  }
  function render() {
    $('swPackage').hidden = !packageView;
    $('swScheduleDetails').hidden = !schedule;
    $('swVersion').hidden = editing || !latest;
    $('swActive').hidden = !active || active === latest;
    $('swEnableReview').hidden = !review;
    if (packageView) {
      const {source, set, items, refresh} = packageView;
      details('swPackageDetails', [['SQL 來源',source.name], ['要項包',set.name], ['快照要項數',items.length]]);
      details('swIdentityDetails', [['來源識別碼',source.source_id], ['要項包識別碼',set.requirement_set_id],
        ['有效快照',set.active_snapshot_id], ['排程識別碼',schedule?.schedule_id], ['UTC',schedule?.next_run_at]]);
      $('swRefresh').textContent = refresh.local_sql_refresh_ready
        ? 'SQL 每次執行前刷新：API 設定與本機受管理 Schedule Worker 的啟動模式已核對。'
        : 'SQL 每次執行前刷新：' + (refreshReasons[refresh.reason] || '尚無法確認。');
    }
    if (schedule) details('swScheduleDetails', [['排程',schedule.name],
      ['狀態',schedule.enabled ? '已啟用' : '未啟用'], ['目前使用版本',active ? versionLabel(active) : '尚未核准'],
      ['下次執行',window.scheduleLocal(schedule.next_run_at,active?.timezone)]]);
    if (active && active !== latest) versionDetails('swActiveDetails', active);
    if (latest) {
      $('swVersionTitle').textContent = latest.status === 'draft' ? '已保存的版本草稿' : '伺服器保存的版本';
      versionDetails('swVersionDetails', latest);
      $('swBlocked').hidden = !latest.activation_blocked_reason;
      $('swBlocked').textContent = messages[latest.activation_blocked_reason] || '伺服器尚未允許啟用此版本。';
    }
    if (review) details('swEnableDetails', [['已核准版本',review.schedule_version_id], ['有效快照',review.snapshot_id],
      ['資料對應版本',review.profile_version_id], ['資料對應 SHA-256',review.profile_sha256],
      ['審閱 SHA-256',review.review_sha256]]);
    renderControls();
    renderItems();
  }
  function clearReview() {
    schedule = active = latest = review = null;
    editing = false;
    $('swConfirm').checked = false;
    $('swTechnical').open = $('swVersionTechnical').open = false;
  }
  function clearPackage() {
    packageView = null;
    offset = 0;
    $('swContent').open = false;
    $('swActive').open = false;
    $('swItems').replaceChildren();
    $('swSchedule').replaceChildren();
    $('enableSummary').textContent = $('swDeadlineCounts').textContent = '';
    for (const id of ['swPackageDetails','swIdentityDetails','swScheduleDetails','swActiveDetails','swVersionDetails','swVersionIdentity','swEnableDetails']) $(id).replaceChildren();
    clearReview();
  }
  async function listSchedules(ctx, setId) {
    const result = [], seen = new Set(), limit = 100;
    for (let offset = 0; ; offset += limit) {
      const url = schedulesPath + '?requirement_set_id=' + encodeURIComponent(setId) + '&limit=' + limit + '&offset=' + offset;
      const page = await request(ctx, url);
      const rows = list(page, 'schedule_id');
      if (page.limit !== limit || page.offset !== offset || rows.length > limit ||
          rows.some(row => row.requirement_set_id !== setId || typeof row.enabled !== 'boolean' ||
            typeof row.name !== 'string' || seen.has(row.schedule_id))) fail();
      for (const row of rows) seen.add(row.schedule_id);
      result.push(...rows);
      if (rows.length < limit) return result;
    }
  }
  async function loadPackage(ctx, preference) {
    const [setResponse, sourceResponse, refresh] = await Promise.all([
      request(ctx, setsPath), request(ctx, sourcesPath), request(ctx, schedulesPath + '/sql-refresh-status')
    ]);
    if (typeof refresh?.local_sql_refresh_ready !== 'boolean' ||
        (refresh.local_sql_refresh_ready ? refresh.reason !== null : !Object.hasOwn(refreshReasons, refresh.reason))) fail();
    const sources = new Map(list(sourceResponse, 'source_id').filter(eligibleSource).map(source => [source.source_id,source]));
    const sets = list(setResponse, 'requirement_set_id');
    const setCount = new Map();
    for (const set of sets) setCount.set(set.source_id, (setCount.get(set.source_id) || 0) + 1);
    const choices = sets.filter(set => idOK(set.active_snapshot_id) && sources.has(set.source_id) && setCount.get(set.source_id) === 1);
    const chooser = $('swSource');
    chooser.replaceChildren(option('', '選擇已匯入的 SQL 要項包'));
    for (const set of choices) {
      const source = sources.get(set.source_id);
      chooser.appendChild(option(set.source_id, set.name + ' ｜ ' + source.name));
    }
    const sourceId = preference.sourceId || (choices.length === 1 ? choices[0].source_id : '');
    if (!sourceId) {
      note(choices.length ? '請選擇 SQL 要項包。' : '目前沒有可使用的 SQL 要項包。');
      return;
    }
    const set = choices.find(row => row.source_id === sourceId);
    if (!set) fail();
    chooser.value = sourceId;
    if ((preference.setId && set.requirement_set_id !== preference.setId) ||
        (preference.snapshotId && set.active_snapshot_id !== preference.snapshotId)) fail();
    const snapshotPath = path('/v1/requirement-snapshots', set.active_snapshot_id);
    const [source, snapshot, itemResponse, associated] = await Promise.all([
      request(ctx, path(sourcesPath, sourceId)), request(ctx, snapshotPath),
      request(ctx, snapshotPath + '/items'), listSchedules(ctx, set.requirement_set_id)
    ]);
    const items = list(itemResponse, 'requirement_id');
    if (!eligibleSource(source) || source.source_id !== sourceId || typeof source.name !== 'string' ||
        snapshot?.snapshot_id !== set.active_snapshot_id || snapshot.requirement_set_id !== set.requirement_set_id ||
        items.some(item => item.snapshot_id !== snapshot.snapshot_id ||
          !idOK(item.requirement_version_id) || typeof item.external_item_id !== 'string' ||
          typeof item.title !== 'string' || typeof item.prompt_content !== 'string')) fail();
    packageView = {source, set, items, schedules:associated, refresh};
    const scheduleChooser = $('swSchedule');
    scheduleChooser.replaceChildren(option('', operator() ? '建立新排程' : '選擇既有排程'));
    for (const row of associated) {
      scheduleChooser.appendChild(option(row.schedule_id, row.name + (row.enabled ? '（已啟用）' : '（停用）')));
    }
    const match = pendingName ? associated.filter(row => row.name === pendingName) : [];
    if (match.length > 1) fail('schedule_draft_name_exists');
    const id = desiredSchedule || match[0]?.schedule_id ||
      (!preference.newSchedule && associated.length === 1 ? associated[0].schedule_id : '');
    if (id && !associated.some(row => row.schedule_id === id)) fail();
    scheduleChooser.value = id;
    if (id) pendingName = '';
    await loadSchedule(ctx, id, preference);
  }
  async function readVersion(ctx, url, metadata) {
    if (!metadata) return null;
    const versionPath = path(url + '/versions', metadata.schedule_version_id);
    const value = await request(ctx, versionPath);
    if (value?.schedule_id !== desiredSchedule || value.schedule_version_id !== metadata.schedule_version_id ||
        value.version_number !== metadata.version_number || value.status !== metadata.status ||
        value.config_sha256 !== metadata.config_sha256 || typeof value.model !== 'string' ||
        typeof value.timezone !== 'string' || !value.recurrence || !Object.hasOwn(policies,value.run_policy) ||
        (value.recurrence.kind === 'weekly' && !Array.isArray(value.recurrence.weekdays))) fail();
    const runnable = value.config_schema_version === 1 && value.common_instruction === null && value.activation_blocked_reason === null;
    const blocked = value.config_schema_version === 2 && typeof value.common_instruction === 'string' &&
      value.common_instruction && validInstruction(value.common_instruction) &&
      typeof value.activation_blocked_reason === 'string' && value.activation_blocked_reason;
    if (!runnable && !blocked) fail();
    const sourceId = packageView.source.source_id, snapshotId = packageView.set.active_snapshot_id;
    const selection = await request(ctx, versionPath+'/selection-preview?source_id='+encodeURIComponent(sourceId)+
      '&snapshot_id='+encodeURIComponent(snapshotId));
    if (selection?.schedule_id !== desiredSchedule || selection.schedule_version_id !== value.schedule_version_id ||
        selection.config_sha256 !== value.config_sha256 || selection.source_id !== sourceId ||
        selection.snapshot_id !== snapshotId || !validSelection(selection)) fail();
    return {...value,selection};
  }
  async function loadSchedule(ctx, id, expected = {}) {
    clearReview();
    desiredSchedule = id;
    if (!id) {
      note(packageView.items.length ? '已讀取有效快照。可選擇既有排程，或建立排程草稿。' :
        '有效快照沒有要項，請先確認來源資料。');
      return;
    }
    const url = path(schedulesPath, id);
    const value = await request(ctx, url);
    const versions = list({items:value?.versions}, 'schedule_version_id');
    if (value.schedule_id !== id || value.requirement_set_id !== packageView.set.requirement_set_id ||
        typeof value.name !== 'string' || typeof value.enabled !== 'boolean' ||
        (value.enabled ? typeof value.next_run_at !== 'string' || !Number.isFinite(Date.parse(value.next_run_at)) :
          value.next_run_at !== null) ||
        versions.some(row => !shaOK(row.config_sha256) || !Number.isSafeInteger(row.version_number) ||
          row.version_number < 1 || !['draft','approved','retired'].includes(row.status)) ||
        new Set(versions.map(row => row.version_number)).size !== versions.length) fail();
    const activeRow = versions.find(row => row.schedule_version_id === value.active_version_id);
    if ((value.active_version_id !== null || value.enabled) && activeRow?.status !== 'approved') fail();
    const latestRow = versions.reduce((last,row) => !last || row.version_number > last.version_number ? row : last, null);
    const observedLatest = await readVersion(ctx, url, latestRow);
    const observedActive = activeRow === latestRow ? observedLatest : await readVersion(ctx, url, activeRow);
    if (expected.name && (value.name !== expected.name || value.enabled || value.active_version_id !== null || observedLatest)) fail();
    if (expected.version && (observedLatest?.schedule_version_id !== expected.version.schedule_version_id ||
        observedLatest.config_sha256 !== expected.version.config_sha256 ||
        observedLatest.status !== expected.version.status || value.enabled !== Boolean(expected.enabled) ||
        (expected.version.status === 'approved' && value.active_version_id !== observedLatest.schedule_version_id) ||
        (expected.enabled && Date.parse(value.next_run_at) !== Date.parse(expected.nextRun)) ||
        (expected.config && (value.active_version_id !== expected.activeId || !sameConfig(observedLatest, expected.config) ||
          observedLatest.common_instruction !== trimInstruction(expected.config.common_instruction))))) fail();
    schedule = value;
    latest = observedLatest;
    active = observedActive;
    if (value.enabled) note('排程已啟用，已從伺服器核對下次執行時間。');
    else if (!latest) note('已核對停用排程。請設定執行週期。');
    else if (latest.activation_blocked_reason) note('已回讀含共同前置指令的草稿。此版本目前無法核准或啟用。');
    else if (!admin()) note('已回讀版本。核准及啟用需要管理員，重新登入後可從此要項包接續。');
    else if (latest.status === 'draft') note('已回讀草稿，請審閱版本內容及要項快照後再核准。');
    else if (latest === active && latest.status === 'approved') {
      note('已回讀核准版本；排程保持停用。');
      try { await readEnableReview(ctx, url); }
      catch (error) {
        if (error.message === 'session_changed') throw error;
        note('排程保持停用。' + (messages[error.message] || '目前無法取得啟用資格，請重新讀取。'));
      }
    } else note('請在進階排程管理中查看各歷史版本。');
  }
  function validSelection(value) {
    const counts = value.selection_counts;
    return value.deadline_policy === 'finite_source_deadline_required' &&
      Number.isFinite(Date.parse(value.selection_at)) &&
      ['eligible_count','missing_deadline_count','expired_count','selected_count'].every(key =>
        Number.isSafeInteger(counts?.[key]) && counts[key] >= 0) &&
      counts.selected_count <= counts.eligible_count &&
      counts.eligible_count + counts.missing_deadline_count + counts.expired_count === packageView.items.length;
  }
  async function readEnableReview(ctx, url) {
    const value = await request(ctx, url + '/enable-review');
    const {source, set} = packageView;
    if (value?.schedule_id !== schedule.schedule_id || value.name !== schedule.name || value.enabled !== false ||
        value.requirement_set_id !== set.requirement_set_id || value.source_id !== source.source_id ||
        value.snapshot_id !== set.active_snapshot_id || value.profile_id !== source.import_profile_id ||
        !idOK(value.profile_version_id) || !shaOK(value.profile_sha256) || !shaOK(value.review_sha256) ||
        value.schedule_version_id !== latest.schedule_version_id || value.version_number !== latest.version_number ||
        value.config_sha256 !== latest.config_sha256 || !sameConfig(value, latest) ||
        value.api_refresh_configured !== true || value.local_worker_refresh_observed !== true ||
        !refOK(value.source_config?.connection_ref) || !refOK(value.source_config?.query_ref) ||
        value.source_config.connection_ref !== source.source_config?.connection_ref ||
        value.source_config?.query_ref !== source.source_config?.query_ref ||
        !validSelection(value)) fail();
    review = value;
    packageView.refresh = {local_sql_refresh_ready:true,reason:null};
    note(value.selection_counts.selected_count ? '排程仍停用。已讀取伺服器啟用審閱，請確認後再啟用。' :
      '下一次到期時間沒有可派工要項，排程維持停用。');
  }
  function snapshotIdentity() {
    return {source_id:packageView.source.source_id, snapshot_id:packageView.set.active_snapshot_id};
  }
  async function applyStep(ctx, action) {
    const set = packageView.set, snapshot = snapshotIdentity();
    const preference = {sourceId:snapshot.source_id,setId:set.requirement_set_id,snapshotId:snapshot.snapshot_id};
    if (action === 'create') {
      pendingName = $('swName').value.trim();
      const result = await request(ctx, schedulesPath + '/drafts',
        {name:pendingName,requirement_set_id:set.requirement_set_id,...snapshot});
      if (!idOK(result?.schedule_id) || result.name !== pendingName || result.requirement_set_id !== set.requirement_set_id ||
          result.enabled !== false || result.active_version_id !== null || result.next_run_at !== null) fail();
      desiredSchedule = result.schedule_id;
      await loadPackage(ctx, {...preference,name:pendingName});
      return;
    }
    const url = path(schedulesPath, schedule.schedule_id), activeId = schedule.active_version_id;
    let expected;
    if (action === 'draft') {
      const config = draftConfig(), number = latest?.version_number ?? 0;
      const result = await request(ctx, url + '/versions/drafts', {...config,requirement_set_id:set.requirement_set_id,
        expected_active_version_id:activeId,latest_version_number:number,sql_snapshot:snapshot});
      if (result?.schedule_id !== schedule.schedule_id || !idOK(result.schedule_version_id) ||
          !shaOK(result.config_sha256) || result.status !== 'draft' || result.version_number !== number + 1) fail();
      expected = {version:result,config,activeId};
    } else if (action === 'approve') {
      const result = await request(ctx, path(url + '/versions', latest.schedule_version_id) + '/approve-reviewed',
        {config_sha256:latest.config_sha256,expected_active_version_id:activeId,sql_snapshot:snapshot});
      if (result?.schedule_id !== schedule.schedule_id || result.schedule_version_id !== latest.schedule_version_id ||
          result.status !== 'approved' || result.config_sha256 !== latest.config_sha256 ||
          result.enabled !== false || result.next_run_at !== null) fail();
      expected = {version:{...latest,status:'approved'}};
    } else if (action === 'enable') {
      const result = await request(ctx, url + '/enable-reviewed', {review_sha256:review.review_sha256});
      if (result?.schedule_id !== schedule.schedule_id || result.schedule_version_id !== latest.schedule_version_id ||
          result.review_sha256 !== review.review_sha256 || result.enabled !== true || !Number.isFinite(Date.parse(result.next_run_at))) fail();
      expected = {version:latest,enabled:true,nextRun:result.next_run_at};
    }
    await loadPackage(ctx, {...preference,...expected});
  }
  async function run(work, write = false) {
    if (busy || !token()) return;
    const ctx = {generation:++generation,token:token()};
    busy = true;
    $('swConfirm').checked = false;
    renderControls();
    note(write ? '送出已確認的操作並回讀，請勿重送。' : '從伺服器讀取要項快照與排程…');
    try {
      await work(ctx);
      if (write && ctx.generation === generation) {
        note('操作成功，已核對儲存結果。' + $('swStatus').textContent);
        $('swStatus').scrollIntoView({block:'center'});
      }
    }
    catch (error) {
      if (ctx.generation !== generation) return;
      clearPackage();
      const message = messages[error.message] || '無法確認伺服器結果。';
      note(write ? message + ' 請先重新讀取要項包及排程，不自動重送。' : message);
    } finally {
      busy = false;
      render();
    }
  }
  $('swRead').addEventListener('click', () => {
    const sourceId = $('swSource').value;
    return run(ctx => loadPackage(ctx,{sourceId}));
  });
  $('swSource').addEventListener('change', () => {
    desiredSchedule = pendingName = '';
    const sourceId = $('swSource').value;
    clearPackage();
    defaults();
    return run(ctx => loadPackage(ctx,{sourceId,newSchedule:true}));
  });
  $('swSchedule').addEventListener('change', () => {
    pendingName = '';
    defaults();
    desiredSchedule = $('swSchedule').value;
    const {source, set} = packageView;
    return run(ctx => loadPackage(ctx,{sourceId:source.source_id,setId:set.requirement_set_id,
      snapshotId:set.active_snapshot_id,newSchedule:!desiredSchedule}));
  });
  window.addEventListener('sraf-open-schedule-wizard', event => {
    if (busy || !idOK(event.detail?.sourceId)) return;
    reset();
    $('editor').hidden = false;
    $('manager').hidden = true;
    desiredSchedule = event.detail.scheduleId || '';
    return run(ctx => loadPackage(ctx,event.detail)).then(() => {
      if (event.detail.edit && schedule?.schedule_id === event.detail.scheduleId && !$('swNewVersion').hidden)
        $('swNewVersion').click();
    });
  });
  $('newSchedule').addEventListener('click', () => {
    if (busy) return;
    reset();
    $('editor').hidden = false;
    $('manager').hidden = true;
    return run(ctx => loadPackage(ctx,{newSchedule:true}));
  });
  $('backSchedules').addEventListener('click', () => $('workspaceSchedules').click());
  window.addEventListener('sraf-close-editor', reset);
  $('swNewVersion').addEventListener('click', () => {
    if (busy || !operator() || !schedule || schedule.enabled) return;
    if (!['daily','weekly','monthly'].includes(latest.recurrence.kind)) {
      note('固定間隔排程需從進階管理修改，以免改變執行週期。');
      return;
    }
    note('已帶入最近保存的設定。修改會另存草稿，核准後才會取代原設定，歷史執行紀錄會保留。');
    $('swModel').value = latest.model;
    $('swTimezone').value = latest.timezone;
    $('swPolicy').value = latest.run_policy;
    $('swInstruction').value = latest.common_instruction ?? '';
    const recurrence = latest.recurrence;
    $('swKind').value = recurrence.kind;
    $('swTime').value = recurrence.local_time ?? '08:00';
    $('swMonthDay').value = recurrence.day ?? '1';
    for (const input of $('swWeekly').querySelectorAll('input')) input.checked = recurrence.weekdays?.includes(Number(input.value)) ?? false;
    editing = true;
    review = null;
    $('swConfirm').checked = false;
    render();
  });
  for (const id of ['swName','swConfig']) $(id).addEventListener('input', () => {
    $('swConfirm').checked = false;
    renderControls();
    renderItems();
  });
  $('swConfirm').addEventListener('change', renderControls);
  $('swCommit').addEventListener('click', () => {
    if (!$('swCommit').disabled && $('swConfirm').checked) return run(ctx => applyStep(ctx,step()),true);
  });
  $('swPrev').addEventListener('click', () => { offset -= PAGE; renderItems(); });
  $('swNext').addEventListener('click', () => { offset += PAGE; renderItems(); });
  function defaults() {
    for (const [id,value] of [['swName',''],['swModel','SRA-Structured Retrieval Agent'],['swTimezone','Asia/Taipei'],
      ['swKind','daily'],['swTime','08:00'],['swMonthDay','1'],['swPolicy','all_active'],['swInstruction','']]) {
      $(id).value = value;
    }
    for (const input of $('swWeekly').querySelectorAll('input')) input.checked = false;
  }
  function reset() {
    generation++;
    desiredSchedule = pendingName = '';
    clearPackage();
    $('swSource').replaceChildren(option('','請先讀取要項包'));
    defaults();
    note(token() ? '請讀取要項包及排程。' : '請先登入 SRAF。');
    render();
  }
  $('authToken').addEventListener('input', reset);
  window.addEventListener('pagehide', reset);
  reset();
})();
