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
