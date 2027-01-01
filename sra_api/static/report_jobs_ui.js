/* Authenticated, owner-scoped Report Job browser UI. No credentials are persisted. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const validId = /^[A-Za-z0-9_-]{1,128}$/;
  const terminal = new Set(['completed', 'failed', 'interrupted', 'cancelled']);
  const statuses = {queued: '等待執行', running: '執行中', completed: '已完成', failed: '執行失敗', interrupted: '服務中斷', cancelled: '已取消'};
  const phases = {
    queued: '等待 Worker 領取',
    unobserved: '舊任務：執行階段未觀測',
    agent_execution: 'Agent 分析／檢索中（可能包含模型等待）',
    docx_export: '正在產製 Word 文件',
    finalizing: '正在寫入與驗證文件',
    completed: '報告已完成',
    failed: '報告執行失敗',
    interrupted: '執行因服務中斷而停止',
    cancelled: '排隊中的任務已取消'
  };
  const reasons = {
    active: '執行中',
    long_running: '耗時較長；尚未確認逾時',
    duration_unavailable: '階段時間無法判定',
    terminal: '已結束'
  };
  const failures = {
    timeout: '實際呼叫逾時',
    rate_limited: '服務請求受到流量限制',
    provider_unavailable: '模型／服務暫時不可用',
    ollama_code_output_stalled: '資料代理人反覆收到空白或無法解析的程式碼，未能執行工具。請維護者核對 Ollama 模型；若同一模型的基本推論正常而問題持續，可依維護流程重新載入，必要時重建該模型標籤。根因待查。',
    report_capacity: '模型輸入或內容預算容不下有效證據，已停止生成',
    report_capacity_unverified: '無法確認模型容量或實際用量，未發布比較版本',
    execution_error: '報告執行發生錯誤'
  };
  let generation = 0;
  let timer = null;
  let controller = null;
  let watching = false;
  let busySubmit = false;
  let currentId = '';
  let completedId = '';
  let initialId = '';
  let initialChecked = false;
  let pendingSubmission = null;
  let authVersion = 0;
  let downloadController = null;
  let historyGeneration = 0;
  let historyController = null;
  let historyBusy = false;
  let historyOffset = 0;
  let archiveDownloadActive = false;
  const archiveId = /^ini_[0-9a-f]{64}$/;
  function initialHistory() { return $('historyKind') && $('historyKind').value === 'initial'; }

  function clearHistory() {
    ++historyGeneration;
    if (archiveDownloadActive) abortDownload();
    if (historyController !== null) historyController.abort();
    historyController = null;
    historyBusy = false;
    historyOffset = 0;
    $('jobRows').replaceChildren();
    $('jobPrev').disabled = true;
    $('jobNext').disabled = true;
    $('jobPage').textContent = '第 1 頁';
    $('listJobsBtn').disabled = false;
  }
  function taipeiCreatedTime(value) {
    // Persisted timestamps remain UTC. Convert only at presentation, and
    // reject malformed legacy values instead of displaying misleading dates.
    if (typeof value !== 'string' || !/(Z|[+-][0-9]{2}:[0-9]{2})$/i.test(value)) return '—';
    const parsed = new Date(value);
    if (!Number.isFinite(parsed.getTime())) return '—';
    return new Intl.DateTimeFormat('zh-TW', {
      timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit',
      day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
      hour12: false
    }).format(parsed) + '（台灣時間）';
  }
  function historyLabel(item, id, useFilename) {
    const title = item.display_title;
    if (typeof title === 'string' && title.trim() === title && title.length > 0 &&
        Array.from(title).length <= 100 && !/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u.test(title)) {
      return title + ' · ' + id;
    }
    if (useFilename && typeof item.filename === 'string' && item.filename.length > 0 &&
        item.filename.length <= 185) return item.filename + ' · ' + id;
    return id;
  }
  function renderHistory(items, offset) {
    const tbody = $('jobRows');
    tbody.replaceChildren();
    for (const item of items) {
      if (!item || typeof item !== 'object' ||
          !safeId(item.job_id) ||
          !Object.prototype.hasOwnProperty.call(statuses, item.status) ||
          !Object.prototype.hasOwnProperty.call(phases, item.phase)) {
        throw new Error('invalid_contract');
      }
      const tr = document.createElement('tr');
      for (const value of [
        historyLabel(item, item.job_id, true), statuses[item.status], phases[item.phase], taipeiCreatedTime(item.created_at)
      ]) {
        const td = document.createElement('td');
        td.textContent = value === null || value === undefined ? '—' : String(value);
        tr.appendChild(td);
      }
      const td = document.createElement('td');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'secondary';
      button.textContent = '追蹤';
      const id = item.job_id;
      button.addEventListener('click', function () { watch(id); });
      td.appendChild(button);
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    if (!items.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = 5;
      td.textContent = '此頁沒有符合目前身分的報告任務。';
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    historyOffset = offset;
    $('jobPage').textContent = '第 ' + (Math.floor(offset / 20) + 1) + ' 頁';
    $('jobPrev').disabled = offset === 0;
    $('jobNext').disabled = items.length < 20;
  }
  function renderInitialHistory(data, offset, run, access) {
    const tbody = $('jobRows');
    tbody.replaceChildren();
    const seen = new Set();
    for (const item of data.items) {
      if (!item || typeof item.report_id !== 'string' || !archiveId.test(item.report_id) ||
          seen.has(item.report_id) || item.execution_mode !== 'ordinary' ||
          item.retention !== 'metadata_only' || taipeiCreatedTime(item.created_at) === '—') {
        throw new Error('invalid_initial_history');
      }
      seen.add(item.report_id);
      const tr = document.createElement('tr');
      for (const value of [historyLabel(item, item.report_id, false), '單輪初報', '留存紀錄（下載時驗證）',
                           taipeiCreatedTime(item.created_at)]) {
        const td = document.createElement('td');
        td.textContent = value;
        tr.appendChild(td);
      }
      const td = document.createElement('td');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'secondary';
      button.textContent = '下載初報 Word';
      button.addEventListener('click', function () {
        if (run === historyGeneration && access === token() && initialHistory()) {
          return download(false, item.report_id, run);
        }
      });
      td.appendChild(button);
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    if (!data.items.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = 5;
      td.textContent = '此頁沒有獨立留存初報；不代表過往未產製初報。';
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    historyOffset = offset;
    $('jobPage').textContent = '第 ' + (Math.floor(offset / 20) + 1) + ' 頁';
    $('jobPrev').disabled = offset === 0;
    $('jobNext').disabled = !data.has_more || offset + 20 > 65535;
  }
  async function loadHistory(offset) {
    if (historyBusy) return;
    const archive = initialHistory();
    const keyword = $('historyKeyword') ? $('historyKeyword').value.trim() : '';
    if (Array.from(keyword).length > 100 || /[\u0000-\u001f\u007f-\u009f]/u.test(keyword)) {
      $('jobListMessage').textContent = '關鍵詞格式不正確。';
      return;
    }
    const filter = archive ? '' : $('jobStatusFilter').value;
    if (filter && !Object.prototype.hasOwnProperty.call(statuses, filter)) {
      $('jobListMessage').textContent = '不支援的狀態篩選，請重新選擇。';
      return;
    }
    const access = token();
    if (!access) {
      $('jobListMessage').textContent = '請先使用 SRAF 帳號登入，並確認具有報告讀取權限。';
      return;
    }
    if (archiveDownloadActive) abortDownload();
    const run = ++historyGeneration;
    const ctrl = new AbortController();
    historyController = ctrl;
    historyBusy = true;
    $('listJobsBtn').disabled = true;
    $('jobPrev').disabled = true;
    $('jobNext').disabled = true;
    $('jobRows').replaceChildren();
    $('jobListMessage').textContent = '正在讀取目前身分的報告清單…';
    try {
      const endpoint = archive ? '/v1/report/jobs/initial-reports?limit=20&offset=' + offset :
        '/v1/report/jobs?limit=20&offset=' + offset + (filter ? '&status=' + encodeURIComponent(filter) : '');
      const searchEndpoint = archive ? '/v1/report/jobs/initial-reports/search' : '/v1/report/jobs/history-search';
      const searchBody = {keyword, limit: 20, offset, status: filter || null};
      const response = await (window.SrafSession?.request ?? fetch)(keyword ? searchEndpoint : endpoint + '&include_titles=true', {
        method: keyword ? 'POST' : 'GET',
        headers: {Authorization: 'Bearer ' + access, ...(keyword ? {'Content-Type': 'application/json'} : {})},
        ...(keyword ? {body: JSON.stringify(searchBody)} : {}),
        signal: ctrl.signal, credentials: 'omit', cache: 'no-store', redirect: 'error'
      });
      if (run !== historyGeneration || ctrl.signal.aborted || access !== token() || archive !== initialHistory()) return;
      if (!response.ok) throw new Error('http_' + response.status);
      const data = await response.json();
      if (run !== historyGeneration || ctrl.signal.aborted || access !== token() || archive !== initialHistory()) return;
      if (!data || !Array.isArray(data.items) || data.items.length > 20 ||
          data.limit !== 20 || data.offset !== offset ||
          (keyword && data.search_applied !== true) ||
          (archive ? (typeof data.has_more !== 'boolean' ||
                      (data.has_more && data.items.length !== 20)) :
            (data.status !== (filter || null) ||
             (filter && data.items.some(item => item.status !== filter))))) {
        throw new Error('invalid_contract');
      }
      if (archive) {
        renderInitialHistory(data, offset, run, access);
        $('jobListMessage').textContent = '已讀取獨立初報留存紀錄；下載時重新核對原始內容。';
      } else {
        renderHistory(data.items, offset);
        $('jobListMessage').textContent = '已讀取此頁本人報告摘要；點選「追蹤」查看真正執行狀態。';
      }
    } catch (_) {
      if (run !== historyGeneration || ctrl.signal.aborted || access !== token() || archive !== initialHistory()) return;
      $('jobListMessage').textContent = '無法取得報告清單（權限或服務異常）；未顯示任何其他帳號資料。';
      $('jobRows').replaceChildren();
    } finally {
      if (historyController === ctrl) {
        historyController = null;
        historyBusy = false;
        $('listJobsBtn').disabled = false;
      }
    }
  }
  function message(value, tone) {
    $('message').textContent = value;
    $('message').className = 'message' + (tone ? ' ' + tone : '');
  }
  function createMessage(value, tone) {
    $('createMessage').textContent = value;
    $('createMessage').className = 'message' + (tone ? ' ' + tone : '');
  }
  const createFailures = {
    401: '登入已失效，請重新登入（HTTP 401）。',
    403: '目前帳號沒有建立報告的權限（HTTP 403）。',
    409: '建立識別碼衝突（HTTP 409）。重新送出前，請先確認任務清單。',
    422: '請檢查報告需求與檔名格式（HTTP 422），修正後再送出。'
  };
  function token() { return $('authToken').value.trim(); }
  function safeId(value) { return validId.test(value) ? value : null; }
  function controls() {
    $('watchBtn').disabled = watching || busySubmit;
    $('stopBtn').disabled = !watching;
    $('submitBtn').disabled = busySubmit || Boolean(pendingSubmission);
    $('retrySubmitBtn').hidden = !pendingSubmission;
    $('retrySubmitBtn').disabled = busySubmit || !pendingSubmission;
    $('discardSubmitBtn').hidden = !pendingSubmission;
    $('discardSubmitBtn').disabled = busySubmit || !pendingSubmission;
    $('prompt').disabled = busySubmit || Boolean(pendingSubmission);
    $('filename').disabled = busySubmit || Boolean(pendingSubmission);
  }
  function abortDownload() {
    if (downloadController !== null) downloadController.abort();
    downloadController = null;
    archiveDownloadActive = false;
    $('downloadBtn').disabled = false;
    $('initialDownloadBtn').disabled = false;
  }
  function clearInitial() {
    initialId = '';
    initialChecked = false;
    $('initialDownloadBtn').hidden = true;
    $('initialReportStatus').hidden = true;
    $('initialReportStatus').textContent = '';
  }
  async function readInitial(job, run, ctrl, access) {
    if (initialChecked || job.execution_mode !== 'adaptive_multiround') return;
    initialChecked = true;
    const current = () => run === generation && !ctrl.signal.aborted &&
      job.job_id === currentId && access === token();
    const note = $('initialReportStatus');
    note.hidden = false;
    note.textContent = '正在核對原始初報留存…';
    try {
      const response = await (window.SrafSession?.request ?? fetch)('/v1/report/jobs/' + encodeURIComponent(job.job_id) + '/initial-report' + '?detail=true', {
        method: 'GET', headers: {Authorization: 'Bearer ' + access},
        signal: ctrl.signal, cache: 'no-store', credentials: 'omit', redirect: 'error'
      });
      if (!current()) return;
      if (!response.ok) throw new Error('initial_unavailable');
      const data = await response.json();
      if (!current()) return;
      if (!data || typeof data.available !== 'boolean') throw new Error('invalid_initial');
      const retention = data.retention;
      // Old backend may return only available. Never enable a contradictory detail.
      if (retention !== undefined &&
          (!['retained','no_verified_reference','reference_only','unverified'].includes(retention) ||
           data.available !== (retention === 'retained'))) throw new Error('invalid_retention');
      initialId = data.available ? job.job_id : '';
      $('initialDownloadBtn').hidden = !initialId;
      if (data.available) {
        note.textContent = '已核對留存的單輪初報；不必等待深度報告，可獨立下載。';
      } else if (retention === 'reference_only') {
        note.textContent = '已有初報關聯，但目前沒有留存內容可下載；原 OpenWebUI 初報連結不變。';
      } else if (retention === 'no_verified_reference') {
        note.textContent = '目前尚無可核實的初報關聯；原 OpenWebUI 初報連結不變。';
      } else if (retention === 'unverified') {
        note.textContent = '目前無法驗證留存初報內容；可重新查詢任務。';
      } else {
        note.textContent = '目前沒有可核實的留存初報；原 OpenWebUI 初報連結不變。';
      }
    } catch (_) {
      if (!current()) return;
      initialId = '';
      $('initialDownloadBtn').hidden = true;
      note.textContent = '無法確認留存初報或下載權限；可重新查詢任務。';
    }
  }
  function stop(text) {
    generation += 1;
    watching = false;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (controller !== null) controller.abort();
    controller = null;
    controls();
    if (text) message(text);
  }
  function renderTiming(job) {
    const node = $('jobTiming');
    if (!node) return; // Older page markup remains compatible.
    const timing = job.progress.timing;
    const seconds = value => typeof value === 'number' && Number.isFinite(value) &&
      value >= 0 && value <= Number.MAX_SAFE_INTEGER ? Math.floor(value) + ' 秒' : '無法確認';
    const queue = timing ? seconds(timing.queue_elapsed_seconds) : '無法確認';
    const execution = timing ? seconds(timing.execution_elapsed_seconds) : '無法確認';
    const total = timing ? seconds(timing.total_elapsed_seconds) : '無法確認';
    let summary = '排隊耗時：' + queue + '；執行耗時：' +
      (job.status === 'queued' ? '尚未開始' : execution) + '；總耗時：' + total + '。';
    // Only the fixed unknown/not-applicable contract is supported in this
    // release. Never render arbitrary numeric bounds or remote reason text.
    if (!terminal.has(job.status)) {
      const eta = job.progress.eta;
      const queued = job.status === 'queued' && eta &&
        eta.schema === 'sraf_word_eta_status_v1' && eta.status === 'unknown' &&
        eta.reason === 'queue_not_calibrated';
      summary += ' Word 完成剩餘時間：尚無可靠預估。' +
        (queued ? ' 目前仍在排隊，尚無可靠的排隊預估。' : '');
    }
    node.textContent = summary;
    node.hidden = false;
  }
  function update(job) {
    const progress = job.progress;
    if (job.job_id !== currentId || !Object.prototype.hasOwnProperty.call(statuses, job.status) ||
        !progress || !Object.prototype.hasOwnProperty.call(phases, progress.phase)) {
      throw new Error('invalid_contract');
    }
    $('progressCard').hidden = false;
    renderTiming(job);
    $('phaseTitle').textContent = phases[progress.phase];
    $('jobStatus').textContent = statuses[job.status];
    $('phaseElapsed').textContent = typeof progress.elapsed_seconds === 'number' &&
      Number.isFinite(progress.elapsed_seconds) && progress.elapsed_seconds >= 0
      ? Math.floor(progress.elapsed_seconds) + ' 秒' : '無法計算';
    $('observation').textContent = reasons[progress.observation] || '狀態未確認';
    $('lastChecked').textContent = new Date().toLocaleTimeString('zh-TW');
    const hasFailure = job.status === 'failed';
    $('failureMessage').hidden = !hasFailure;
    $('failureMessage').textContent = hasFailure ? (failures[progress.failure_category] || '報告執行失敗（原因未分類）') : '';
    completedId = job.status === 'completed' ? currentId : '';
    $('downloadBtn').hidden = !completedId;
    $('downloadBtn').textContent = job.execution_mode === 'adaptive_multiround'
      ? '下載智慧深度報告 Word' : '下載已完成的 Word';
    if (job.execution_mode !== 'adaptive_multiround') clearInitial();
    window.SrafReportWriting?.selectJob?.(job, {watch, download: id => download(false, null, null, id)});
  }
  function clearNround() {
    const node = $('nroundProgress');
    if (node) { node.hidden = true; node.textContent = ''; }
  }
  async function readNround(job, run, ctrl, access) {
    clearNround();
    const node = $('nroundProgress');
    if (!node || job.nround_progress_available !== true) return;
    const current = () => run === generation && !ctrl.signal.aborted &&
      job.job_id === currentId && access === token();
    try {
      const response = await (window.SrafSession?.request ?? fetch)('/v1/report/jobs/' + encodeURIComponent(job.job_id) + '/nround-progress', {
        method: 'GET', headers: {Authorization: 'Bearer ' + access},
        signal: ctrl.signal, cache: 'no-store', credentials: 'omit', redirect: 'error'
      });
      if (!current()) return;
      if (!response.ok) throw new Error('progress_unavailable');
      const data = await response.json();
      if (!current()) return;
      const labels = {
        CREATED: '等待開始檢索',
        SEARCHING: '正在搜尋相關資料',
        ASSESSING: '正在評估本輪證據（可能包含語意覆核）',
        ASSESSED: '本輪證據評估已完成',
        PLANNING: '正在規劃下一輪補充檢索策略',
        TERMINAL: '多輪檢索已停止'
      };
      // Fixed descriptions only. Do not display arbitrary server strings or
      // infer a successful final report from a retrieval stop reason.
      const stops = {
        SUFFICIENT: '證據達到目前檢索停止條件',
        DIMINISHING_RETURNS: '新增證據增益有限',
        NO_EXPECTED_GAIN: '未觀察到值得繼續的預期增益',
        NO_NEW_QUERY_PLAN: '沒有新的可用檢索計畫',
        NO_NEW_STRATEGY: '沒有新的可用檢索策略',
        ROUND_BUDGET_EXHAUSTED: '檢索輪次額度已用完',
        RESOURCE_BUDGET_EXHAUSTED: '資源額度已用完',
        LATE_BUDGET_EXHAUSTED: '剩餘資源額度不足',
        USER_KEYWORDS_LOCKED: '使用者關鍵詞限制',
        SAME_PLAN_SEARCH_INCOMPLETE: '本輪檢索完整性未確認',
        REQUEST_LEVEL_ASSESSMENT_REQUIRED: '整體證據評估尚未確認',
        EVIDENCE_VALIDATION_FAILED: '證據驗證未通過',
        PLANNER_FAILED_CLOSED: '策略規劃未通過驗證',
        DATE_PARSE_SUSPECTED: '日期解析有疑慮',
        INVALID_CONTEXT: '檢索上下文未通過驗證',
        INCONSISTENT_ROUND_HISTORY: '輪次紀錄不一致',
        PLANNER_STOPPED: '策略規劃已停止',
        UNTRUSTED_NEXT_ROUND_SCOPE: '下一輪範圍未通過驗證',
        STALE_ROUND_HISTORY: '輪次紀錄已失效',
        UNTRACKED_QUERY_ADMISSION: '查詢准入紀錄未確認',
        CANCELLED: '任務已取消'
      };
      const states = new Set(['QUEUED','RUNNING','RETRIEVAL_STOPPED','INTERRUPTED','FAILED','CANCELLED']);
      const bounded = (value, max) => Number.isInteger(value) && value >= 0 && value <= max;
      if (!data || data.schema !== 'sraf_nround_owned_progress_v1' ||
          data.report_job_status !== job.status || !states.has(data.state) ||
          !Object.prototype.hasOwnProperty.call(labels, data.phase) ||
          !bounded(data.round_number, 8) || !bounded(data.completed_rounds, data.round_number) ||
          !bounded(data.es_calls_this_round, 1000)) throw new Error('invalid_progress');
      // Main Job lifecycle wins; a stale sidecar can never imply work is
      // still running, or that Word is complete or factually verified.
      let stage;
      if (terminal.has(job.status)) {
        stage = '任務已結束，以下為最後保存的檢索紀錄';
      } else if (job.status === 'queued') {
        stage = '等待 Worker 領取；尚未確認開始檢索';
      } else if (job.progress.phase === 'docx_export' || job.progress.phase === 'finalizing') {
        stage = phases[job.progress.phase] + '；以下為最後保存的檢索紀錄';
      } else if (data.state !== 'RUNNING' && data.phase !== 'TERMINAL') {
        stage = '檢索階段未確認；以任務主狀態為準';
      } else {
        stage = labels[data.phase];
      }
      const round = data.round_number === 0 ? '尚無已記錄的檢索輪次' :
        '已記錄第 ' + data.round_number + ' 輪';
      let summary = '深度多輪檢索｜' + stage + '｜' + round +
        '，已完成 ' + data.completed_rounds +
        ' 輪；本輪已核准 ES 呼叫 ' + data.es_calls_this_round +
        ' 次（非成功次數）。';
      if (data.phase === 'TERMINAL') {
        const reason = Object.prototype.hasOwnProperty.call(stops, data.termination)
          ? stops[data.termination] : '未確認';
        summary += ' 檢索停止原因：' + reason + '；不等於 Word 已完成。';
      }
      if (!terminal.has(job.status) && !$('jobTiming')) {
        summary += ' 預估剩餘時間：尚無可靠預估。';
      }
      node.textContent = summary;
      node.hidden = false;
    } catch (_) {
      if (!current()) return;
      node.textContent = '深度檢索紀錄目前無法確認；以任務主狀態為準。';
      node.hidden = false;
    }
  }
  function pollLater(run, delay) {
    if (!watching || run !== generation) return;
    if (document.hidden) {
      message('分頁在背景時暫停查詢；回到此頁後會重新取得最新狀態。', 'warning');
      return;
    }
    timer = setTimeout(function () { timer = null; poll(run); }, delay);
  }
  async function poll(run) {
    if (!watching || run !== generation || document.hidden) return;
    const ctrl = new AbortController();
    controller = ctrl;
    const access = token();
    try {
      const response = await (window.SrafSession?.request ?? fetch)('/v1/report/jobs/' + encodeURIComponent(currentId), {
        method: 'GET', headers: {Authorization: 'Bearer ' + access},
        signal: ctrl.signal, cache: 'no-store', credentials: 'omit', redirect: 'error'
      });
      if (run !== generation) return;
      if (!response.ok) {
        clearNround();
        clearInitial();
        if ([401, 403, 404].includes(response.status)) {
          abortDownload();
          window.SrafReportWriting?.selectJob?.(null);
          stop();
          completedId = '';
          $('downloadBtn').hidden = true;
          message(response.status === 404 ? '找不到任務，或目前帳號沒有讀取權限。' : '登入已失效或沒有 Report Job 讀取權限。', 'error');
          return;
        }
        message('查詢失敗（HTTP ' + response.status + '），尚未確認任務狀態；稍後自動重試。', 'warning');
        pollLater(run, response.status === 429 ? 15000 : 10000);
        return;
      }
      const job = await response.json();
      if (run !== generation) return;
      update(job);
      await readNround(job, run, ctrl, access);
      if (run !== generation || ctrl.signal.aborted || access !== token()) return;
      await readInitial(job, run, ctrl, access);
      if (run !== generation || ctrl.signal.aborted || access !== token()) return;
      if (terminal.has(job.status)) {
        stop();
        message(job.status === 'completed' ? '報告已完成，可下載 Word；內容、數據與引用仍須查核。' :
          job.status === 'interrupted' ? '服務已中斷此任務；系統不會自動重跑。' :
           job.status === 'cancelled' ? '排隊中的報告任務已取消，不會執行或產生 Word。' :
            '任務已失敗，請查看分類原因。', job.status === 'completed' ? 'success' : 'error');
      } else {
        message(progressMessage(job.progress), job.progress.long_running ? 'warning' : '');
        pollLater(run, 3000);
      }
    } catch (err) {
      if (run !== generation || ctrl.signal.aborted) return;
      clearNround();
      clearInitial();
      message('無法確認伺服器最新狀態（網路或回應格式異常）；10 秒後再試。', 'warning');
      pollLater(run, 10000);
    } finally {
      if (controller === ctrl) controller = null;
    }
  }
  function progressMessage(progress) {
    return progress.long_running
      ? '本階段耗時較長，仍在執行或等待；不能據此判定模型排隊、卡死或 Timeout。'
      : '已取得伺服器即時狀態。每 3 秒更新一次。';
  }
  function watch(id) {
    const parsed = safeId(id);
    if (!parsed) { message('Job ID 格式不正確。', 'error'); return; }
    if (!token()) { message('請先使用 SRAF 帳號登入後追蹤。', 'error'); return; }
    stop();
    abortDownload();
    window.SrafReportWriting?.selectJob?.(null);
    currentId = parsed;
    completedId = '';
    $('jobId').value = parsed;
    $('progressCard').hidden = true;
    clearNround();
    clearInitial();
    $('downloadBtn').hidden = true;
    watching = true;
    controls();
    message('查詢中…');
    poll(generation);
  }
  async function sendCreate(attempt) {
    if (busySubmit || !attempt || !token() || attempt.authVersion !== authVersion) return;
    const access = token();
    stop();
    busySubmit = true;
    controls();
    createMessage('正在送出報告需求…');
    try {
      const response = await (window.SrafSession?.request ?? fetch)('/v1/report/jobs', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: 'Bearer ' + access,
          'Idempotency-Key': attempt.key
        },
        body: attempt.body,
        cache: 'no-store', credentials: 'omit', redirect: 'error'
      });
      // A token change might invalidate ownership while the request is in flight.
      if (authVersion !== attempt.authVersion) {
        // The shared session clears an expired bearer before returning 401.
        if (response.status === 401 && authVersion === attempt.authVersion + 1 && !token()) {
          createMessage(createFailures[401], 'error');
        }
        return;
      }
      if (!response.ok) {
        if (response.status === 408 || response.status === 429 || response.status >= 500) {
          pendingSubmission = attempt;
          createMessage('伺服器回應異常（HTTP ' + response.status +
            '），結果尚未確認。請使用「重試送出」，或先確認任務清單。', 'warning');
          return;
        }
        pendingSubmission = null;
        createMessage(createFailures[response.status] ||
          '建立失敗（HTTP ' + response.status + '）。請檢查後再試。', 'error');
        return;
      }
      if (response.status !== 202) throw new Error('unexpected_status');
      const data = await response.json();
      if (authVersion !== attempt.authVersion) return;
      if (!data || !safeId(data.job_id)) throw new Error('invalid_contract');
      pendingSubmission = null;
      $('prompt').value = '';
      window.SrafReportWriting?.clearOverride(attempt.body);
      $('jobId').value = data.job_id;
      createMessage('已建立報告任務，開始追蹤進度。', 'success');
      watch(data.job_id);
    } catch (_) {
      if (authVersion !== attempt.authVersion) return;
      pendingSubmission = attempt;
      createMessage('網路中斷或回應異常，尚未確認報告是否已建立。請使用「重試送出」，或先確認任務清單。', 'warning');
    } finally {
      busySubmit = false;
      controls();
    }
  }
  async function submit() {
    if (busySubmit || pendingSubmission) return;
    const access = token();
    const prompt = $('prompt').value.trim();
    const filename = $('filename').value.trim();
    if (!access) { createMessage('請先使用 SRAF 帳號登入，並確認具有建立報告權限。', 'error'); return; }
    if (!prompt) { createMessage('請先輸入報告需求。', 'error'); return; }
    const nonce = window.SrafSession?.newRequestNonce?.();
    if (!nonce) {
      createMessage('瀏覽器無法安全產生請求識別碼，請更換瀏覽器或改用 HTTPS。', 'error');
      return;
    }
    const payload = {prompt: prompt};
    if (filename) payload.filename = filename;
    const writing = window.SrafReportWriting?.override();
    if (writing) payload.report_preferences = writing;
    await sendCreate({key: 'sraf-report-' + nonce, body: JSON.stringify(payload), authVersion});
  }
  async function retrySubmit() {
    if (!pendingSubmission) return;
    // The original body and key are reused unchanged; no fresh POST identity.
    await sendCreate(pendingSubmission);
  }
  function discardSubmit() {
    if (busySubmit || !pendingSubmission) return;
    pendingSubmission = null;
    controls();
    createMessage('已放棄本頁的待確認重試資料。原請求仍可能已建立報告；重新送出前請先核對，否則可能產生重複任務。', 'warning');
  }
  function authorizedDocxFilename(disposition, fallback) {
    if (typeof disposition !== 'string') return fallback;
    let filename = '';
    const extended = /(?:^|;)\s*filename\*\s*=\s*utf-8'[^']*'([^;]+)/i.exec(disposition);
    if (extended) {
      try { filename = decodeURIComponent(extended[1].trim()); }
      catch (_) { return fallback; }
    } else {
      const quoted = /(?:^|;)\s*filename\s*=\s*"((?:\\.|[^"\\])*)"/i.exec(disposition);
      if (quoted) {
        filename = quoted[1].replace(/\\(.)/g, '$1');
      } else {
        const unquoted = /(?:^|;)\s*filename\s*=\s*([^;\s]+)/i.exec(disposition);
        if (unquoted) filename = unquoted[1];
      }
    }
    filename = filename.trim();
    // Do not trust Content-Disposition as a local path or arbitrary extension.
    if (!filename || filename.length > 240 ||
        /[\/\\\x00-\x1f\x7f]/.test(filename) ||
        filename === '.' || filename === '..' || !/\.docx$/i.test(filename)) {
      return fallback;
    }
    return filename;
  }
  async function download(initial = false, standaloneId = null, historyRun = null, comparisonId = null) {
    const archive = standaloneId !== null;
    const selection = currentId;
    const id = archive ? standaloneId : comparisonId ?? (initial ? initialId : completedId);
    if (archive && (typeof id !== 'string' || !archiveId.test(id) ||
        historyRun !== historyGeneration || !initialHistory())) return;
    if (!id || !safeId(id) || !token()) {
      message(initial ? '請先確認原始初報留存及有效的 SRAF 登入狀態。' :
        '只有已完成的任務可以下載，且必須使用有效的 SRAF 登入狀態。', 'error');
      return;
    }
    // Reject overlapping downloads and bind the response to this identity + Job.
    if (downloadController !== null) return;
    const version = authVersion;
    const access = token();
    const ctrl = new AbortController();
    downloadController = ctrl;
    archiveDownloadActive = archive;
    const stillAuthorized = () =>
      !ctrl.signal.aborted && downloadController === ctrl &&
      access === token() && authVersion === version &&
      (archive ? historyRun === historyGeneration && initialHistory() :
        comparisonId !== null ? currentId === selection : currentId === id &&
        (initial ? authVersion === version && initialId === id : authVersion === version && completedId === id));
    const reportMessage = (value, tone) => archive
      ? $('jobListMessage').textContent = value : message(value, tone);
    $('downloadBtn').disabled = true;
    $('initialDownloadBtn').disabled = true;
    try {
      const response = await (window.SrafSession?.request ?? fetch)('/v1/report/jobs/' +
        (archive ? 'initial-reports/' + encodeURIComponent(id) + '/word' :
          encodeURIComponent(id) + (initial ? '/initial-word' : '/word')), {
        method: 'GET', headers: {Authorization: 'Bearer ' + access},
        signal: ctrl.signal, cache: 'no-store', credentials: 'omit', redirect: 'error'
      });
      if (!stillAuthorized()) return;
      if (!response.ok) {
        if (initial && [401, 403, 404].includes(response.status)) {
          clearInitial();
        }
        reportMessage(response.status === 401 || response.status === 403 || response.status === 404
          ? '無法下載：沒有權限或找不到成果。'
          : '下載失敗（HTTP ' + response.status + '），請確認文件是否仍可用。', 'error');
        return;
      }
      const blob = await response.blob();
      // A token or selected Job may change while the browser reads the bytes.
      if (!stillAuthorized()) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = authorizedDocxFilename(response.headers.get('content-disposition'),
        (initial || archive ? 'initial-' : 'report-') + id + '.docx');
      anchor.style.display = 'none';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 30000);
      reportMessage('已向瀏覽器提供 Word 下載；請先核對內容及證據，再作正式用途。', 'success');
    } catch (_) {
      if (stillAuthorized()) reportMessage('下載連線失敗；請檢查網路與權限後再試。', 'error');
    } finally {
      if (downloadController === ctrl) {
        downloadController = null;
        archiveDownloadActive = false;
        $('downloadBtn').disabled = false;
        $('initialDownloadBtn').disabled = false;
      }
    }
  }
  if ($('historyKind')) $('historyKind').addEventListener('change', function () {
    clearHistory();
    $('jobStatusFilter').disabled = initialHistory();
    $('jobListMessage').textContent = '報告類型已變更；請重新讀取自己的清單。';
  });
  $('jobStatusFilter').addEventListener('change', function () {
    clearHistory();
    $('jobListMessage').textContent = '篩選已變更；請按「讀取我的報告紀錄」取得新的授權清單。';
  });
  if ($('historyKeyword')) $('historyKeyword').addEventListener('input', function () {
    clearHistory();
    $('jobListMessage').textContent = '關鍵詞已變更；請重新讀取自己的清單。';
  });
  $('listJobsBtn').addEventListener('click', function () { loadHistory(0); });
  $('jobPrev').addEventListener('click', function () {
    if (!historyBusy && historyOffset > 0) loadHistory(Math.max(0, historyOffset - 20));
  });
  $('jobNext').addEventListener('click', function () {
    if (!historyBusy) loadHistory(historyOffset + 20);
  });
  $('watchBtn').addEventListener('click', function () { watch($('jobId').value.trim()); });
  $('stopBtn').addEventListener('click', function () { stop('已停止自動查詢。原任務仍由伺服器執行，不會被取消。'); });
  $('submitBtn').addEventListener('click', submit);
  $('retrySubmitBtn').addEventListener('click', retrySubmit);
  $('discardSubmitBtn').addEventListener('click', discardSubmit);
  $('downloadBtn').addEventListener('click', function () { return download(false); });
  $('initialDownloadBtn').addEventListener('click', function () { return download(true); });
  $('authToken').addEventListener('input', function () {
    ++authVersion;
    pendingSubmission = null;
    createMessage('');
    if ($('historyKeyword')) $('historyKeyword').value = '';
    clearHistory();
    $('jobListMessage').textContent = '身分已變更；請重新讀取自己的清單。';
    $('progressCard').hidden = true;
    clearNround();
    clearInitial();
    abortDownload();
    if (watching) stop('認證已變更；請重新查詢以確認權限。');
    completedId = '';
    $('downloadBtn').hidden = true;
    controls();
  });
  document.addEventListener('visibilitychange', function () {
    if (!watching) return;
    if (document.hidden) {
      if (timer !== null) clearTimeout(timer);
      timer = null;
    } else if (controller === null && timer === null) {
      poll(generation);
    }
  });
  window.addEventListener('pagehide', function () {
    ++authVersion;
    pendingSubmission = null;
    createMessage('');
    $('authToken').value = '';
    if ($('historyKeyword')) $('historyKeyword').value = '';
    clearHistory();
    $('progressCard').hidden = true;
    clearNround();
    clearInitial();
    abortDownload();
    stop();
    controls();
  });
  // A fragment contains only an opaque Job ID, never an authorization token.
  // Browser fragments are not sent in HTTP requests; no fetch is performed
  // until the user supplies their own credential and clicks the watch button.
  function prefillLinkedJob() {
    const fragment = window.location && typeof window.location.hash === 'string'
      ? window.location.hash : '';
    if (fragment.length > 133) return;
    const match = /^#job=([A-Za-z0-9_-]{1,128})$/.exec(fragment);
    if (!match) return;
    $('jobId').value = match[1];
    message('已載入指定的報告任務 ID。請使用 SRAF 帳號登入，再按「追蹤」確認權限與真正進度。');
  }
  prefillLinkedJob();
  controls();
})();
