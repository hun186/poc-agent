(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const session = window.SrafSession;
  const endpoint = '/v1/system-settings';
  const evidenceEndpoint = endpoint + '/report-evidence';
  const labels = {ordinary:'一般報告上限', deep:'多輪深度報告配置目標', restricted:'離線重播上限', frontend:'介面保留片段'};
  const arcStatus = {disabled:'停用', eligible_for_observation:'可進入觀察',
    configuration_blocked:'配置不符', requires_runtime_scope:'須符合執行條件'};
  let settings = [];
  let groups = [];
  let generation = 0;
  let previewGeneration = 0;
  const inputs = new Map();
  let storage = null;
  let saving = false;
  const sourceLabels = {environment:'啟動環境', local:'本機設定檔', profile:'環境專用設定檔',
    base:'共用設定檔', default:'程式預設', unknown:'來源未確認'};
  const processLabels = {api:'API', report_job:'Report Job Worker', schedule:'Schedule Worker',
    handoff:'Handoff Worker', independent:'獨立程序'};
  const processStatus = {ready:'運作中', disabled:'停用', not_running:'未啟動',
    unavailable:'未就緒', not_observed:'狀態未確認'};
  const observations = {
    current_api:'本 API 實際讀取的報告上限。',
    shared_environment:'與本 API 共用程序環境。個別任務仍有各自的輸入限制。',
    dispatch_readiness:'依同次啟動的派工狀態判斷；獨立程序的設定值未確認。',
    disabled:'本次 API 啟動停用了排程。獨立程序的設定值未確認。',
    unconfirmed:'缺少該程序的設定值讀回。',
  };
  const comparison = {different:'已保存值待重新啟動', matching:'目前數值一致',
    overridden:'部分已保存值由啟動環境覆蓋', unknown:'一致性未確認', not_applicable:'此程序不使用報告證據上限'};

  function element(tag, text, css) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (css) node.className = css;
    return node;
  }
  function display(value) {
    if (value === null) return '無法判定';
    if (typeof value === 'boolean') return value ? '啟用' : '停用';
    return String(value);
  }
  function counts(id, data) {
    $(id).replaceChildren();
    for (const [key, label] of Object.entries(labels)) {
      const item = element('div', '');
      item.append(element('span', label), element('strong', Number.isInteger(data[key]) ? data[key] + ' 段' : '無法判定'));
      $(id).append(item);
    }
  }
  function renderList() {
    const query = $('settings-search').value.trim().toLowerCase();
    const category = $('settings-category').value;
    const rows = settings.filter(row => (!category || row.group === category) &&
      (query || row.kind !== 'editable') &&
      [row.name,row.label,row.group,row.purpose].join(' ').toLowerCase().includes(query));
    const list = $('settings-rows');
    list.replaceChildren();
    $('settings-count').textContent = rows.length ? '顯示 ' + rows.length + ' 項設定' : '沒有符合的設定。';
    for (const [index, name] of groups.entries()) {
      if (category && category !== name) continue;
      const matching = rows.filter(row => row.group === name);
      if (!matching.length) continue;
      const group = element('details', '', 'setting-group');
      group.open = Boolean(index === 0 || query || category);
      group.append(element('summary', name + '（' + matching.length + '）'));
      for (const row of matching) {
        const details = element('details', '', 'setting-row');
        const summary = element('summary', row.label);
        const value = row.state === 'invalid' ? '值無法使用' :
          row.state === 'unknown' ? '未確認' : display(row.value);
        summary.append(element('span', value, 'setting-value'));
        details.append(summary, element('p', row.purpose),
          element('p', '預設 ' + display(row.default) + '。' + row.limits, 'hint'),
          element('p', row.timing, 'hint'));
        if (row.source) details.append(element('p', '生效來源：' + sourceLabels[row.source], 'hint'));
        const keys = row.active_key && row.active_key !== row.name ? row.name + ' ← ' + row.active_key : row.name;
        details.append(element('code', keys + ' · ' + row.consumer, 'hint'));
        group.append(details);
      }
      list.append(group);
    }
  }
  function clearPreview() {
    ++previewGeneration;
    for (const id of ['evidence-output','evidence-deploy']) $(id).hidden = true;
    $('evidence-deploy').open = false;
    $('evidence-snippet').textContent = '';
    $('evidence-feedback').textContent = '';
    $('evidence-preview').disabled = false;
  }
  function renderProcesses(processes) {
    const box = $('evidence-processes');
    box.replaceChildren();
    for (const row of processes) {
      const details = element('details', '', 'setting-row');
      const summary = element('summary', processLabels[row.name]);
      const status = row.observation === 'dispatch_readiness' && row.status === 'ready'
        ? '同次啟動可派工' : processStatus[row.status];
      summary.append(element('span', status, 'setting-value'));
      details.append(summary, element('p', comparison[row.consistency], 'hint'));
      if (row.observation) details.append(element('p', observations[row.observation], 'hint'));
      if (row.values) {
        for (const [name, value] of Object.entries(row.values)) {
          if (inputs.has(name)) details.append(element('p', inputs.get(name).label + '：' + display(value), 'hint'));
        }
      }
      box.append(details);
    }
  }
  function mount(data) {
    settings = data.settings;
    groups = data.groups;
    storage = data.report_evidence;
    const all = element('option', '全部分類');
    all.value = '';
    $('settings-category').replaceChildren(all);
    for (const category of groups) {
      $('settings-category').append(element('option', category));
    }
    for (const row of settings.filter(item => Object.hasOwn(storage.fields, item.name))) {
      const group = element('div', '');
      const label = element('label', row.label);
      const input = document.createElement('input');
      const rowCap = row.name.startsWith('REPORT_MAX');
      const field = storage.fields[row.name];
      const initial = field.saved_state === 'set' ? field.saved : row.value;
      Object.assign(input, {type:'number', step:'1', min:rowCap ? '1' : '0',
        max:rowCap ? '10000' : '1000000', required:true, value:typeof initial === 'number' ? initial : ''});
      const entry = {input, initial:input.value, fallback:row.default, label:row.label, reset:false};
      input.addEventListener('input', () => { entry.reset = false; clearPreview(); });
      const saved = {unset:'未設定', unresolved:'值無法判定', unavailable:'無法讀取'}[field.saved_state]
        || display(field.saved);
      let state = sourceLabels[field.source];
      if (Object.hasOwn(storage.environment_values, row.name)) {
        state += ' ' + display(storage.environment_values[row.name]);
      }
      if (field.overridden) state += ' 優先，已保存值被覆蓋';
      else if (field.pending) state += ' · 待重新啟動';
      else if (field.pending === null) state += ' · 生效差異未確認';
      input.id = 'setting-' + row.name;
      label.htmlFor = input.id;
      const note = element('small',
        '生效 ' + display(row.value) + ' · 保存 ' + saved + ' · 預設 ' + row.default, 'hint');
      note.id = input.id + '-state';
      input.setAttribute('aria-describedby', note.id);
      const more = element('details', '', 'setting-field-details');
      more.append(element('summary', '用途與設定名稱'), element('p', row.purpose), element('code', row.name));
      group.append(label, input, note, element('small', state, 'hint'), more);
      inputs.set(row.name, entry);
      $('evidence-fields').append(group);
    }
    $('settings-source').textContent = data.source_order;
    for (const [name, flag] of Object.entries(data.arc.features)) {
      $('settings-arc').append(element('p', name + ' · ' + (arcStatus[flag.status] || '未能判定'), 'hint'));
    }
    counts('current-counts', data.report_counts);
    $('evidence-storage').textContent = storage.writable ? '保存至既有本機環境設定檔。' :
      '目前只能預覽，儲存位置無法安全修改。';
    $('evidence-save').disabled = !storage.writable;
    renderProcesses(data.processes);
    renderList();
    $('settings-content').hidden = false;
  }
  function status(message) {
    $('settings-status').textContent = message;
    $('settings-status').hidden = !message;
  }
  async function load() {
    const run = ++generation;
    const token = session.read();
    $('settings-content').hidden = true;
    $('settings-login').hidden = false;
    storage = null;
    inputs.clear();
    $('evidence-save-result').textContent = '';
    $('evidence-fields').replaceChildren();
    $('settings-arc').replaceChildren();
    clearPreview();
    if (!token || !session.canSend()) {
      status(token ? '請先在登入頁確認目前的連線方式。' : '請登入以查閱部署設定。');
      return;
    }
    try {
      const reply = await session.request(endpoint, {method:'GET', headers:{Authorization:'Bearer ' + token}});
      if (run !== generation) return;
      if (reply.status === 401) { session.clear(token); status('登入已失效。'); return; }
      if (reply.status === 403) { status('目前帳號沒有查閱部署設定的權限。'); return; }
      if (!reply.ok) throw new Error('settings_unavailable');
      const data = await reply.json();
      if (run !== generation || token !== session.read()) return;
      $('settings-login').hidden = true;
      status('');
      mount(data);
      return true;
    } catch (_) {
      if (run === generation) status('暫時無法查閱系統設定。');
    }
  }
  function changedValues() {
    const values = {};
    for (const [name, field] of inputs) {
      if (!field.reset && field.input.value === field.initial) continue;
      if (!field.input.value || !field.input.reportValidity()) {
        field.input.focus();
        return null;
      }
      values[name] = field.input.valueAsNumber;
    }
    return values;
  }
  async function preview() {
    const token = session.read();
    if (!token || $('settings-content').hidden) return;
    clearPreview();
    const run = previewGeneration;
    const values = changedValues();
    if (!values || saving) return;
    $('evidence-preview').disabled = true;
    try {
      const reply = await session.request(evidenceEndpoint + '/preview', {
        method:'POST', headers:{Authorization:'Bearer ' + token,'Content-Type':'application/json'},
        body:JSON.stringify(values)
      });
      if (run !== previewGeneration) return;
      if (reply.status === 401) { session.clear(token); load(); return; }
      if (!reply.ok) throw new Error('preview_unavailable');
      const plan = await reply.json();
      if (run !== previewGeneration || token !== session.read()) return;
      counts('evidence-output', plan.report_counts);
      $('evidence-output').hidden = false;
      const changes = Object.entries(plan.changes);
      const notes = [changes.length ? '試算完成。' : '預覽值與目前設定相同。'];
      if (plan.frontend_raised) notes.push('介面保留上限會提高至一般報告上限。');
      if (plan.restricted_capped) notes.push('A9 離線重播仍最多選取 120 段。');
      if (plan.overridden.length) notes.push('部分欄位仍由啟動環境優先決定。');
      $('evidence-feedback').textContent = notes.join(' ');
      $('evidence-snippet').textContent = changes.map(([name, change]) => name + '=' + change.to).join('\n');
      $('evidence-deploy').hidden = !changes.length;
    } catch (_) {
      if (run === previewGeneration) $('evidence-feedback').textContent = '無法預覽，請檢查輸入或重新登入。';
    } finally {
      if (run === previewGeneration) $('evidence-preview').disabled = false;
    }
  }
  async function save() {
    const token = session.read();
    if (!token || saving || !storage?.writable || $('settings-content').hidden) return;
    const values = changedValues();
    if (!values) return;
    if (!Object.keys(values).length) {
      $('evidence-save-result').textContent = '目前沒有需要儲存的修改。';
      return;
    }
    clearPreview();
    const run = generation;
    const result = $('evidence-save-result');
    saving = true;
    for (const {input} of inputs.values()) input.disabled = true;
    for (const id of ['evidence-save','evidence-defaults','evidence-reload','evidence-preview']) $(id).disabled = true;
    result.textContent = '正在儲存…';
    try {
      const reply = await session.request(evidenceEndpoint, {method:'PUT',
        headers:{Authorization:'Bearer ' + token,'Content-Type':'application/json'},
        body:JSON.stringify({revision:storage.revision, settings:values})});
      if (run !== generation || token !== session.read()) return;
      if (reply.status === 409) { result.textContent = '設定檔已變更，請重新讀取後再編輯。'; return; }
      if (reply.status === 401) { session.clear(token); await load(); return; }
      if (!reply.ok || (await reply.json()).status !== 'saved') throw new Error('save_unverified');
      if (run !== generation || token !== session.read()) return;
      if (await load()) result.textContent = '已儲存。待重新啟動或受啟動環境覆蓋的欄位已標示。';
    } catch (_) {
      if (run === generation) result.textContent = '無法確認儲存結果。請重新讀取設定。';
    } finally {
      saving = false;
      for (const {input} of inputs.values()) input.disabled = false;
      for (const id of ['evidence-defaults','evidence-reload','evidence-preview']) $(id).disabled = false;
      $('evidence-save').disabled = !storage?.writable;
    }
  }
  $('evidence-save').addEventListener('click', save);
  $('evidence-reload').addEventListener('click', load);
  $('settings-search').addEventListener('input', renderList);
  $('settings-category').addEventListener('change', renderList);
  $('evidence-preview').addEventListener('click', preview);
  $('evidence-defaults').addEventListener('click', () => {
    clearPreview();
    for (const [name, field] of inputs) {
      field.input.value = field.fallback;
      field.reset = storage.fields[name].saved !== field.fallback;
    }
    $('evidence-feedback').textContent = '已填入程式預設值，儲存後才會更新設定檔。';
  });
  window.addEventListener('storage', event => {
    if (event.key === session.key || event.key === null) load();
  });
  window.addEventListener('pagehide', () => {
    ++generation;
    $('settings-content').hidden = true;
    clearPreview();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) load(); });
  load();
})();
