(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const session = window.SrafSession;
  const endpoint = '/v1/system-settings';
  const labels = {ordinary:'一般報告選取', restricted:'受限分析選取', frontend:'介面保留片段'};
  const arcStatus = {disabled:'停用', eligible_for_observation:'可進入觀察',
    configuration_blocked:'配置不符', requires_runtime_scope:'須符合執行條件'};
  let settings = [];
  let generation = 0;
  let previewGeneration = 0;
  const inputs = new Map();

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
      item.append(element('span', label), element('strong', data[key] === null ? '無法判定' : data[key] + ' 段'));
      $(id).append(item);
    }
  }
  function renderList() {
    const query = $('settings-search').value.trim().toLowerCase();
    const category = $('settings-category').value;
    const rows = settings.filter(row => (!category || row.category === category) &&
      [row.name,row.label,row.category,row.purpose].join(' ').toLowerCase().includes(query));
    $('settings-rows').replaceChildren();
    $('settings-count').textContent = rows.length ? '顯示 ' + rows.length + ' 項設定' : '沒有符合的設定。';
    for (const row of rows) {
      const details = element('details', '', 'setting-row');
      const summary = element('summary', row.label);
      summary.append(element('span', display(row.value), 'setting-value'));
      details.append(summary, element('p', row.purpose),
        element('p', '預設 ' + display(row.default) + '。' + row.limits, 'hint'),
        element('p', row.timing, 'hint'), element('code', row.name + ' · ' + row.consumer, 'hint'));
      $('settings-rows').append(details);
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
  function mount(data) {
    settings = data.settings;
    const all = element('option', '全部分類');
    all.value = '';
    $('settings-category').replaceChildren(all);
    for (const category of new Set(settings.map(row => row.category))) {
      $('settings-category').append(element('option', category));
    }
    for (const row of settings.filter(item => /^REPORT_(MAX_EVIDENCE|EV_)/.test(item.name))) {
      const label = element('label', row.label);
      const input = document.createElement('input');
      const rowCap = row.name.startsWith('REPORT_MAX');
      Object.assign(input, {type:'number', step:'1', min:rowCap ? '1' : '0',
        max:rowCap ? '10000' : '1000000', required:true,
        value:typeof row.value === 'number' ? row.value : ''});
      input.addEventListener('input', clearPreview);
      label.append(input);
      inputs.set(row.name, {input, fallback:row.default});
      $('evidence-fields').append(label);
    }
    $('settings-source').textContent = data.source_order;
    for (const [name, flag] of Object.entries(data.arc.features)) {
      $('settings-arc').append(element('p', name + ' · ' + (arcStatus[flag.status] || '未能判定'), 'hint'));
    }
    counts('current-counts', data.report_counts);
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
    inputs.clear();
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
    } catch (_) {
      if (run === generation) status('暫時無法查閱系統設定。');
    }
  }
  async function preview() {
    const token = session.read();
    if (!token || $('settings-content').hidden) return;
    clearPreview();
    const run = previewGeneration;
    const values = {};
    for (const [name, field] of inputs) {
      if (!field.input.reportValidity()) return;
      values[name] = field.input.valueAsNumber;
    }
    $('evidence-preview').disabled = true;
    try {
      const reply = await session.request(endpoint + '/report-evidence/preview', {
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
      if (plan.restricted_capped) notes.push('受限分析仍套用原有上限。');
      $('evidence-feedback').textContent = notes.join(' ');
      $('evidence-snippet').textContent = changes.map(([name, change]) => name + '=' + change.to).join('\n');
      $('evidence-deploy').hidden = !changes.length;
    } catch (_) {
      if (run === previewGeneration) $('evidence-feedback').textContent = '無法預覽，請檢查輸入或重新登入。';
    } finally {
      if (run === previewGeneration) $('evidence-preview').disabled = false;
    }
  }
  $('settings-search').addEventListener('input', renderList);
  $('settings-category').addEventListener('change', renderList);
  $('evidence-preview').addEventListener('click', preview);
  $('evidence-defaults').addEventListener('click', () => {
    clearPreview();
    for (const {input, fallback} of inputs.values()) input.value = fallback;
    $('evidence-feedback').textContent = '預覽欄位已恢復預設。';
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
