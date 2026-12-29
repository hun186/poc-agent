/* Account defaults and one-job overrides. Preview only resolves settings. */
(function () {
  'use strict';
  const token = document.getElementById('authToken');
  const template = document.getElementById('reportWritingFields');
  const fields = ['detail', 'structure', 'presentation'];
  const api = '/v1/report/writing-profile';
  let authVersion = 0;
  let saved = null;
  let busy = false;
  let readAttempted = false;

  function mount(id) {
    const panel = document.getElementById(id);
    panel.querySelector('.writing-fields').append(template.content.cloneNode(true));
    const result = panel.querySelector('.writing-result');
    const get = name => panel.querySelector('[name="' + name + '"]');
    const useInstructions = get('use_instructions');
    const instructions = get('instructions');
    const toggle = () => {
      instructions.closest('label').hidden = !useInstructions.checked;
    };
    function status(text) {
      result.textContent = text;
      result.hidden = !text;
    }
    function write(data) {
      for (const field of fields) get(field).value = data[field] || '';
      useInstructions.checked = Object.hasOwn(data, 'instructions');
      instructions.value = data.instructions || '';
      toggle();
      status('');
    }
    function read() {
      const values = {};
      for (const field of fields) {
        if (get(field).value) values[field] = get(field).value;
      }
      if (useInstructions.checked) values.instructions = instructions.value.trim();
      return values;
    }
    function preview(base) {
      const data = {...base, ...read()};
      const labels = fields.map(field =>
        Array.from(get(field).options).find(option => option.value === data[field])?.text
      );
      status(labels.join(' · ') + (data.instructions ? '\n' + data.instructions : '\n沒有自訂撰寫指令') +
        '\n此預覽顯示套用的偏好，尚未生成報告。');
    }
    useInstructions.addEventListener('change', toggle);
    return {panel, status, write, read, preview};
  }

  const profile = mount('writingProfile');
  const once = mount('writingOnce');
  const regen = mount('writingRegeneration');
  const comparison = document.getElementById('regenerationComparison');
  const versions = document.getElementById('regenerationVersions');
  const regenForm = document.getElementById('regenerationForm');
  const regenButton = document.getElementById('regenerateReportBtn');
  const replayPath = id => '/v1/report/jobs/' + encodeURIComponent(id) + '/regeneration';
  let selected = null;
  let replayRevision = 0;
  let replayBusy = false;
  let replayAttempt = null;

  function selectJob(job, actions) {
    if (job && selected?.job.job_id === job.job_id && selected.job.status === job.status) return;
    const keepOpen = job && selected?.job.job_id === job.job_id && regen.panel.open;
    ++replayRevision;
    selected = job ? {job, actions} : null;
    replayBusy = false;
    replayAttempt = null;
    regen.write({});
    regenForm.hidden = true;
    regenButton.disabled = false;
    regenForm.querySelectorAll('input,select,textarea').forEach(field => {field.disabled = false;});
    comparison.replaceChildren();
    versions.replaceChildren();
    regen.panel.hidden = !job || job.execution_mode === 'adaptive_multiround' ||
      (job.execution_mode !== 'fixed_evidence' && job.status !== 'completed');
    regen.panel.open = Boolean(keepOpen && !regen.panel.hidden);
    if (regen.panel.open) loadRegeneration();
  }

  function displayValue(value) {
    return value ?? '未提供';
  }

  function action(label, callback) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary';
    button.textContent = label;
    button.addEventListener('click', callback);
    return button;
  }

  function renderRegeneration(data, actions) {
    const {original, selected: current, root_job_id: rootId, selected_job_id: id} = data;
    if (!original) {
      regen.status('這份報告缺少完整的模型輸入快照，無法直接重生成。');
      return;
    }
    const table = document.createElement('table');
    table.className = 'history-table';
    const fieldLabel = (name, value) =>
      Array.from(regen.panel.querySelector('[name="' + name + '"]').options)
        .find(option => option.value === value)?.text;
    const rows = [
      ['比較項目', '原始報告', ...(id === rootId ? [] : ['所選版本'])],
      ['送入模型的證據段數', 'input_evidence'],
      ['模型', 'model'],
      ['等待上限（秒）', 'timeout_seconds'],
      ['模型生成耗時（秒）', 'elapsed_seconds'],
      ['輸入 Token', 'input_tokens'],
      ['輸出 Token', 'output_tokens'],
      ['輸出 Token 設定', value => value.requested_output_tokens ?? '模型服務預設'],
      ['停止原因', value => ({stop:'正常停止',length:'達到長度上限'})[value.stop_reason]],
      ['截斷', value => value.truncated === null ? null : value.truncated ? '是' : '否'],
      ['詳細程度', value => fieldLabel('detail', value.writing.detail)],
      ['報告章節', value => fieldLabel('structure', value.writing.structure)],
      ['呈現形式', value => fieldLabel('presentation', value.writing.presentation)],
      ['自訂撰寫指令', value => value.writing.instructions || '無'],
    ];
    const heading = table.createTHead().insertRow();
    for (const label of rows.shift()) {
      const cell = document.createElement('th');
      cell.textContent = label;
      heading.append(cell);
    }
    const body = table.createTBody();
    for (const [label, field] of rows) {
      const row = body.insertRow();
      row.insertCell().textContent = label;
      for (const value of id === rootId ? [original] : [original,current]) {
        row.insertCell().textContent = value ?
          displayValue(typeof field === 'function' ? field(value) : value[field]) : '等待生成紀錄';
      }
    }
    comparison.replaceChildren(table);
    const items = [action('下載原始 Word', () => actions.download(rootId))];
    if (id !== rootId) items.push(action('查看原始報告', () => actions.watch(rootId)));
    if (id !== rootId && data.selected_status === 'completed') {
      items.push(action('下載所選版本的 Word', () => actions.download(id)));
    }
    for (const [index, version] of data.versions.entries()) {
      if (version.job_id !== id) items.push(action(
        '查看重生成版本 ' + (data.versions.length - index),
        () => actions.watch(version.job_id)));
    }
    versions.replaceChildren(...items);
    regenForm.hidden = !current || data.status !== 'available';
    if (current) regen.write(current.writing);
    if (data.status === 'generation_settings_changed') {
      regen.status('模型或生成設定已變更，原報告及比較紀錄仍可查看。');
    }
  }

  async function loadRegeneration() {
    if (!selected || replayBusy) return;
    const {job, actions} = selected;
    const revision = replayRevision;
    replayBusy = true;
    try {
      const response = await window.SrafSession.request(replayPath(job.job_id), {
        headers:{Authorization:'Bearer ' + token.value}, cache:'no-store',
      });
      if (!response.ok) throw new Error('report_input_unavailable');
      const data = await response.json();
      if (revision === replayRevision) renderRegeneration(data, actions);
    } catch (_) {
      if (revision === replayRevision) regen.status('目前無法查閱這份報告的重生成資料。');
    } finally {
      if (revision === replayRevision) replayBusy = false;
    }
  }

  async function regenerate() {
    if (!selected || replayBusy || regenForm.hidden || !token.value) return;
    if (!replayAttempt) {
      const nonce = window.crypto?.randomUUID?.() ||
        (window.crypto?.getRandomValues && Array.from(window.crypto.getRandomValues(new Uint8Array(16)),
          number => number.toString(16).padStart(2,'0')).join(''));
      if (!nonce) {
        regen.status('此瀏覽器無法安全建立重新生成請求。');
        return;
      }
      const preferences = {instructions:'', ...regen.read()};
      replayAttempt = {key:nonce, body:JSON.stringify({report_preferences:preferences})};
    }
    const revision = replayRevision;
    const {job, actions} = selected;
    replayBusy = true;
    regenButton.disabled = true;
    regenForm.querySelectorAll('input,select,textarea').forEach(field => {field.disabled = true;});
    try {
      const response = await window.SrafSession.request(replayPath(job.job_id), {
        method:'POST', headers:{Authorization:'Bearer ' + token.value,
          'Content-Type':'application/json', 'Idempotency-Key':replayAttempt.key},
        body:replayAttempt.body, cache:'no-store',
      });
      if (revision !== replayRevision) return;
      if (response.status === 409) {
        const error = await response.json().catch(() => ({}));
        if (revision !== replayRevision) return;
        replayAttempt = null;
        regen.status(error.detail === 'report_generation_settings_changed'
          ? '模型或生成設定已變更，請重新讀取原報告。'
          : '無法確認這次重新生成，請重新讀取原報告。');
        return;
      }
      if (!response.ok) throw new Error('report_replay_unavailable');
      const data = await response.json();
      if (revision === replayRevision) actions.watch(data.job_id);
    } catch (_) {
      if (revision === replayRevision) regen.status('尚未確認建立結果。重試會沿用同一份請求。');
    } finally {
      if (revision === replayRevision) {
        replayBusy = false;
        regenButton.disabled = false;
        if (!replayAttempt) regenForm.querySelectorAll('input,select,textarea').forEach(field => {field.disabled = false;});
      }
    }
  }

  regen.panel.addEventListener('toggle', () => {
    if (regen.panel.open && regenForm.hidden) loadRegeneration();
  });
  regenButton.addEventListener('click', regenerate);

  function controls() {
    profile.panel.querySelectorAll('button,select,input,textarea').forEach(element => {
      element.disabled = busy || !readAttempted;
    });
    once.panel.querySelector('.writing-preview').disabled = busy;
  }

  async function load(method) {
    const access = token.value;
    if (!access || busy) return;
    readAttempted = true;
    const version = authVersion;
    busy = true;
    controls();
    try {
      const headers = {Authorization: 'Bearer ' + access};
      const options = {method, headers};
      if (method === 'PUT') {
        headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(profile.read());
      }
      const response = await window.SrafSession.request(api, options);
      if (!response.ok) throw new Error('writing_profile_unavailable');
      const data = await response.json();
      if (version !== authVersion) return;
      saved = data;
      profile.write(data.profile);
      if (method === 'PUT') profile.status('已儲存。');
      if (method === 'DELETE') profile.status('已恢復系統預設。');
    } catch (_) {
      if (version === authVersion) profile.status('無法讀取或更新撰寫偏好。請確認登入後重試。');
    } finally {
      if (version === authVersion) {
        busy = false;
        controls();
      }
    }
  }

  function sessionChanged() {
    ++authVersion;
    selectJob(null);
    busy = false;
    readAttempted = false;
    saved = null;
    for (const editor of [profile, once]) {
      editor.write({});
      editor.panel.open = false;
      editor.panel.hidden = !token.value;
    }
    controls();
    if (token.value && window.location.hash === '#writing-profile') {
      profile.panel.open = true;
      profile.panel.scrollIntoView({block:'start'});
    }
  }

  profile.panel.querySelector('.writing-save').addEventListener('click', () => load('PUT'));
  profile.panel.querySelector('.writing-reset').addEventListener('click', () => load('DELETE'));
  profile.panel.querySelector('.writing-preview').addEventListener('click', () => {
    if (saved) profile.preview(saved.defaults);
    else profile.status('請先讀取可用的帳號設定。');
  });
  once.panel.querySelector('.writing-preview').addEventListener('click', () => {
    if (saved) once.preview(saved.effective);
    else once.status('帳號偏好目前無法讀取。');
  });
  for (const editor of [profile, once]) {
    editor.panel.addEventListener('toggle', () => {
      if (editor.panel.open && !saved) load('GET');
    });
  }
  token.addEventListener('input', sessionChanged);
  window.SrafReportWriting = {
    selectJob,
    override() {
      const value = once.read();
      return Object.keys(value).length ? value : undefined;
    },
    clearOverride(body) {
      const submitted = JSON.parse(body).report_preferences || {};
      if (JSON.stringify(submitted) === JSON.stringify(once.read())) {
        once.write({});
        once.panel.open = false;
      }
    }
  };
})();
