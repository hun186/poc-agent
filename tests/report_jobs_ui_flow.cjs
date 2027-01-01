'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'sra_api', 'static', 'report_jobs_ui.js'), 'utf8');
const ids = ['authToken','prompt','filename','jobId','watchBtn','stopBtn','submitBtn','downloadBtn',
  'progressCard','message','createMessage','phaseTitle','jobStatus','phaseElapsed','observation','lastChecked','failureMessage',
  'jobTiming','nroundProgress','initialReportStatus','initialDownloadBtn','retrySubmitBtn','discardSubmitBtn','listJobsBtn','jobListMessage','jobRows','jobPrev','jobNext','jobPage','jobStatusFilter','historyKind','historyKeyword'];
const elements = Object.fromEntries(ids.map(id => [id, {
  value: '', hidden: false, disabled: false, textContent: '', className: '', handlers: {}, children: [],
  addEventListener(kind, fn) { this.handlers[kind] = fn; },
  appendChild(child) { this.children.push(child); },
  replaceChildren(...xs) { this.children = xs; }
}]));
const events = {};
const calls = [];
const planned = [];
const timers = new Map();
let nextTimer = 0;
let downloadClicks = 0;
const downloadedNames = [];
function response(status, body, disposition = null) {
  return {status, ok: status >= 200 && status < 300,
    headers: {get: (key) => key.toLowerCase() === 'content-disposition' ? disposition : null},
    json: async () => body, blob: async () => ({size: 10})};
}
const document = {
  hidden: false,
  getElementById: (id) => elements[id],
  addEventListener: (kind, fn) => { events[kind] = fn; },
  body: {appendChild() {}},
  createElement(tag) { return {
    tag, style: {}, children: [], textContent: '', handlers: {}, disabled: false,
    addEventListener(kind, fn) { this.handlers[kind] = fn; },
    appendChild(child) { this.children.push(child); },
    replaceChildren(...xs) { this.children = xs; },
    click() { downloadClicks++; downloadedNames.push(this.download); },
    remove() {}
  }; }
};
let uuidCounter = 0;
const window = {
  addEventListener: (kind, fn) => { events[kind] = fn; },
  location: {protocol:'https:',hostname:'fixture.test'},
  crypto: {randomUUID() {uuidCounter++; return '00000000-0000-4000-8000-' + String(uuidCounter).padStart(12,'0');}}
};
const sandbox = {
  document, window, AbortController, console,
  fetch: async (url, opts) => {
    calls.push({url, opts});
    assert.equal(opts.credentials, 'omit');
    assert.equal(opts.cache, 'no-store');
    assert.equal(opts.redirect, 'error');
    const next = planned.shift();
    assert.ok(next, 'unexpected network request');
    return next;
  },
  setTimeout: (fn, delay) => { timers.set(++nextTimer, {fn, delay}); return nextTimer; },
  clearTimeout: (key) => { timers.delete(key); },
  URL: {createObjectURL() { return 'blob:test'; }, revokeObjectURL() {}}
};
const sessionSource = fs.readFileSync(path.join(__dirname, '..', 'sra_api', 'static', 'sraf_web_session.js'), 'utf8');
const context = vm.createContext(sandbox);
vm.runInContext(sessionSource, context, {filename:'sraf_web_session.js'});
vm.runInContext(source, context, {filename:'report_jobs_ui.js'});
const tick = async () => new Promise(resolve => setImmediate(resolve));
function fire(id, kind='click') { return elements[id].handlers[kind](); }
function progress(jobId, status, phase, long=false) {
  return {job_id: jobId, status, progress: {
    phase, elapsed_seconds: long ? 45 : 1, long_running: long,
    observation: status === 'completed' || status === 'failed' || status === 'cancelled' ? 'terminal' : long ? 'long_running' : 'active',
    failure_category: status === 'failed' ? 'timeout' : null
  }};
}
(async () => {
  elements.authToken.value = 'secret';
  elements.prompt.value = 'fixture without entropy';
  const standardCrypto = window.crypto;
  window.crypto = {};
  await fire('submitBtn');
  assert.match(elements.createMessage.textContent, /無法安全產生/);
  assert.equal(calls.length, 0);
  window.crypto = standardCrypto;
  elements.jobId.value = 'job-A';
  const timed = progress('job-A','running','agent_execution',true);
  timed.progress.timing = {queue_elapsed_seconds: 12, execution_elapsed_seconds: 45, total_elapsed_seconds: 57};
  timed.progress.eta = {schema:'sraf_word_eta_status_v1',status:'unknown',reason:'live_cohort_unavailable',lower_ms:null,upper_ms:null};
  planned.push(response(200, timed));
  fire('watchBtn');
  await tick();
  assert.match(elements.phaseTitle.textContent, /Agent/);
  assert.match(elements.jobTiming.textContent, /排隊耗時：12 秒；執行耗時：45 秒；總耗時：57 秒/);
  assert.match(elements.jobTiming.textContent, /尚無可靠預估/);
  assert.match(elements.message.textContent, /不能據此判定/);
  assert.equal(elements.downloadBtn.hidden, true);
  assert.equal(timers.size, 1);
  const [key, scheduled] = [...timers][0];
  assert.equal(scheduled.delay, 3000);
  timers.delete(key);
  planned.push(response(200, progress('job-A','completed','completed')));
  scheduled.fn();
  await tick();
  assert.equal(elements.downloadBtn.hidden, false);
  assert.doesNotMatch(elements.jobTiming.textContent, /剩餘時間/);
  assert.equal(timers.size, 0);
  planned.push(response(200, null, 'attachment; filename="requested-report.docx"'));
  await fire('downloadBtn');
  assert.equal(downloadClicks, 1);
  assert.equal(downloadedNames.at(-1), 'requested-report.docx');
  assert.equal(calls.at(-1).url, '/v1/report/jobs/job-A/word');
  assert.equal(calls.at(-1).opts.headers.Authorization, 'Bearer secret');
  planned.push(response(200, null, "attachment; filename*=utf-8''" + encodeURIComponent('資料分析.docx')));
  await fire('downloadBtn');
  assert.equal(downloadedNames.at(-1), '資料分析.docx');
  // Unsafe, malformed or missing filename must not be a path on the user's machine.
  planned.push(response(200, null, 'attachment; filename="../../evil.docx"'));
  await fire('downloadBtn');
  assert.equal(downloadedNames.at(-1), 'report-job-A.docx');
  planned.push(response(200, null, "attachment; filename*=utf-8''%invalid"));
  await fire('downloadBtn');
  assert.equal(downloadedNames.at(-1), 'report-job-A.docx');
  planned.push(response(200, null));
  await fire('downloadBtn');
  assert.equal(downloadedNames.at(-1), 'report-job-A.docx');
  // A DOCX fetch accepted under the old bearer must not download after a
  // principal switch, even if response.blob() completes after AbortController.abort().
  let releaseBlob;
  const delayedDownload = response(200, null, 'attachment; filename="prior-owner.docx"');
  delayedDownload.blob = () => new Promise(resolve => { releaseBlob = resolve; });
  const clicksBeforeChange = downloadClicks;
  planned.push(delayedDownload);
  const pendingDownload = fire('downloadBtn');
  await tick();
  assert.equal(typeof releaseBlob, 'function');
  const signalForOldOwner = calls.at(-1).opts.signal;
  assert.equal(signalForOldOwner.aborted, false);
  elements.authToken.value = 'another-owner-token';
  fire('authToken', 'input');
  assert.equal(signalForOldOwner.aborted, true);
  releaseBlob({size: 10});
  await pendingDownload;
  assert.equal(downloadClicks, clicksBeforeChange);
  assert.equal(elements.downloadBtn.hidden, true);
  elements.authToken.value = 'secret';
  fire('authToken', 'input');

  // The only timers after downloads are local blob URL revocations.
  timers.clear();
  elements.jobId.value = 'job-B';
  planned.push(response(404, {detail: 'SECRET-SERVER-ERROR'}));
  fire('watchBtn');
  await tick();
  assert.match(elements.message.textContent, /找不到任務/);
  assert.doesNotMatch(elements.message.textContent, /SECRET/);
  assert.equal(elements.stopBtn.disabled, true);
  assert.equal(elements.downloadBtn.hidden, true);
  assert.equal(timers.size, 0);

  elements.prompt.value = 'PRIVATE PROMPT';
  elements.filename.value = 'test.docx';
  planned.push(response(202, {job_id: 'job-C', status:'queued'}));
  planned.push(response(200, progress('job-C','queued','queued')));
  await fire('submitBtn');
  await tick();
  assert.equal(calls.at(-2).url, '/v1/report/jobs');
  assert.equal(JSON.parse(calls.at(-2).opts.body).prompt, 'PRIVATE PROMPT');
  assert.equal(calls.at(-2).opts.headers['Idempotency-Key'], 'sraf-report-00000000-0000-4000-8000-000000000001');
  assert.equal(elements.retrySubmitBtn.hidden, true);
  assert.equal(elements.prompt.value, '');
  assert.equal(elements.jobId.value, 'job-C');
  assert.match(elements.phaseTitle.textContent, /等待/);
  assert.match(elements.jobTiming.textContent, /執行耗時：尚未開始/);
  assert.match(elements.jobTiming.textContent, /尚無可靠預估/);
  fire('stopBtn');
  assert.match(elements.message.textContent, /不會被取消/);
  assert.equal(timers.size, 0);

  elements.jobId.value = 'job-D';
  planned.push(response(200, progress('job-D','failed','failed')));
  fire('watchBtn');
  await tick();
  assert.match(elements.failureMessage.textContent, /逾時/);
  assert.equal(elements.downloadBtn.hidden, true);
  assert.equal(timers.size, 0);

  // Queued-only cancellation is terminal; never endlessly poll or offer a Word download.
  elements.jobId.value = 'job-cancelled';
  planned.push(response(200, progress('job-cancelled','cancelled','cancelled')));
  fire('watchBtn');
  await tick();
  assert.match(elements.jobStatus.textContent, /已取消/);
  assert.match(elements.phaseTitle.textContent, /已取消/);
  assert.match(elements.message.textContent, /已取消/);
  assert.equal(elements.downloadBtn.hidden, true);
  assert.equal(elements.stopBtn.disabled, true);
  assert.equal(timers.size, 0);

  elements.jobId.value = 'job-E';
  planned.push(response(200, progress('job-E','running','docx_export')));
  fire('watchBtn');
  await tick();
  assert.equal(timers.size, 1);
  elements.authToken.value = 'new-secret';
  fire('authToken','input');
  assert.equal(timers.size, 0);
  assert.equal(elements.stopBtn.disabled, true);
  assert.equal(elements.downloadBtn.hidden, true);
  // A transport failure leaves an ambiguous POST result: no blind retry.
  elements.prompt.value = 'SECOND PRIVATE PROMPT';
  elements.filename.value = 'second.docx';
  planned.push(Promise.reject(new Error('connection dropped')));
  const beforeUnknown = calls.length;
  await fire('submitBtn');
  assert.equal(calls.length, beforeUnknown + 1);
  assert.equal(elements.retrySubmitBtn.hidden, false);
  assert.equal(elements.discardSubmitBtn.hidden, false);
  assert.equal(elements.submitBtn.disabled, true);
  assert.equal(elements.prompt.disabled, true);
  const firstAttempt = calls.at(-1);
  const firstKey = firstAttempt.opts.headers['Idempotency-Key'];
  assert.ok(firstKey.startsWith('sraf-report-'));
  assert.match(elements.createMessage.textContent, /重試送出/);
  await fire('submitBtn');
  assert.equal(calls.length, beforeUnknown + 1, 'new unkeyed POST must be blocked while unresolved');
  // Reuse the ORIGINAL body and key even if page data was programmatically modified.
  elements.prompt.value = 'DO NOT SUBMIT NEW VALUE';
  planned.push(response(202, {job_id:'job-retry',status:'queued'}));
  planned.push(response(200, progress('job-retry','queued','queued')));
  await fire('retrySubmitBtn');
  await tick();
  const posts = calls.filter(c => c.url === '/v1/report/jobs');
  const last = posts.at(-1);
  assert.equal(last.opts.headers['Idempotency-Key'], firstKey);
  assert.equal(last.opts.body, firstAttempt.opts.body);
  assert.equal(elements.retrySubmitBtn.hidden, true);
  assert.equal(elements.submitBtn.disabled, false);
  assert.equal(elements.prompt.disabled, false);
  assert.equal(elements.jobId.value, 'job-retry');
  assert.match(elements.phaseTitle.textContent, /等待/);

  // Determinate HTTP 409 is not an ambiguous transport result: no retry.
  elements.prompt.value = 'THIRD PRIVATE PROMPT';
  planned.push(response(409,{detail:'never leak server error'}));
  await fire('submitBtn');
  assert.equal(elements.retrySubmitBtn.hidden, true);
  assert.doesNotMatch(elements.createMessage.textContent, /never leak/);
  assert.match(elements.createMessage.textContent, /識別碼衝突/);

  // Manual discard warns that the original request can still exist.
  elements.prompt.value = 'FOURTH PRIVATE PROMPT';
  planned.push(Promise.reject(new Error('network uncertain')));
  await fire('submitBtn');
  assert.equal(elements.retrySubmitBtn.hidden, false);
  fire('discardSubmitBtn');
  assert.equal(elements.retrySubmitBtn.hidden, true);
  assert.match(elements.createMessage.textContent, /可能產生重複/);

  // Changing credentials invalidates any pending attempt and clear on pagehide.
  planned.push(Promise.reject(new Error('network uncertain')));
  await fire('submitBtn');
  assert.equal(elements.retrySubmitBtn.hidden, false);
  elements.authToken.value = 'switch-account';
  fire('authToken','input');
  assert.equal(elements.retrySubmitBtn.hidden, true);
  assert.equal(elements.submitBtn.disabled, false);
  events.pagehide();
  assert.equal(elements.authToken.value, '');

  // Explicit owner history GET displays only safe metadata, never extra fields.
  elements.authToken.value = 'secret';
  fire('authToken','input');
  planned.push(response(200, {items:[
    {job_id:'job-history-A',status:'completed',phase:'completed',
      created_at:'2026-11-08T10:00:00Z',filename:'secret.docx',prompt:'DO NOT SHOW'}
  ],limit:20,offset:0,status:null}));
  fire('listJobsBtn');
  await tick();  // DOM click listener does not return the fetch Promise.
  assert.equal(calls.at(-1).url,'/v1/report/jobs?limit=20&offset=0&include_titles=true');
  assert.equal(calls.at(-1).opts.method,'GET');
  assert.equal(calls.at(-1).opts.headers.Authorization,'Bearer secret');
  assert.equal(elements.jobRows.children.length,1,
    'history status=' + elements.jobListMessage.textContent +
    ' pending=' + planned.length + ' last_url=' + calls.at(-1).url);
  assert.equal(elements.jobRows.children[0].children[0].textContent,'secret.docx · job-history-A');
  assert.match(elements.jobRows.children[0].children[3].textContent, /2026.*11.*08.*18:00:00.*台灣時間/);
  assert.doesNotMatch(elements.jobRows.children[0].children[3].textContent, /T10:00:00Z/);
  assert.equal(elements.jobRows.children[0].children[2].textContent,'報告已完成');
  assert.equal(elements.jobPrev.disabled,true);
  assert.equal(elements.jobNext.disabled,true);
  assert.doesNotMatch(JSON.stringify(elements.jobRows.children),/DO NOT SHOW/);
  // A Job in this list uses the existing owner-authorized status route.
  planned.push(response(200, progress('job-history-A','completed','completed')));
  elements.jobRows.children[0].children[4].children[0].handlers.click();
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/job-history-A');
  assert.equal(elements.jobId.value,'job-history-A');

  // Valid title takes precedence; missing title falls back to filename or ID.
  planned.push(response(200,{items:[
    {job_id:'job-title',status:'completed',phase:'completed',filename:'fallback.docx',display_title:'聯合國外交回應'},
    {job_id:'job-invalid-title',status:'completed',phase:'completed',filename:'fallback.docx',display_title:'bad\u202etitle'},
    {job_id:'job-id-only',status:'completed',phase:'completed',display_title:null}
  ],limit:20,offset:0,status:null}));
  fire('listJobsBtn');
  await tick();
  assert.deepEqual(elements.jobRows.children.map(row=>row.children[0].textContent),
    ['聯合國外交回應 · job-title','fallback.docx · job-invalid-title','job-id-only']);
  // Both filtered and unfiltered histories must handle persisted cancelled status.
  planned.push(response(200, {items:[{
    job_id:'job-history-cancelled',status:'cancelled',phase:'cancelled',
    created_at:'2026-11-09T01:00:00Z'
  }],limit:20,offset:0,status:null}));
  fire('listJobsBtn');
  await tick();
  assert.equal(elements.jobRows.children.length,1);
  assert.equal(elements.jobRows.children[0].children[1].textContent,'已取消');
  assert.equal(elements.jobRows.children[0].children[2].textContent,'排隊中的任務已取消');

  // Status filter is applied server-side before pagination, never to an arbitrary page.
  const beforeFilter = calls.length;
  elements.jobStatusFilter.value = 'failed';
  fire('jobStatusFilter', 'change');
  assert.equal(calls.length, beforeFilter, 'filter change must not auto-fetch');
  assert.equal(elements.jobRows.children.length, 0);
  assert.equal(elements.jobPage.textContent, '第 1 頁');
  planned.push(response(200, {items:[{
    job_id:'job-failed',status:'failed',phase:'failed',
    created_at:'2026-11-09T03:00:00Z'
  }],limit:20,offset:0,status:'failed'}));
  fire('listJobsBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs?limit=20&offset=0&status=failed&include_titles=true');
  assert.equal(elements.jobRows.children.length,1);
  assert.equal(elements.jobRows.children[0].children[0].textContent,'job-failed');
  assert.equal(elements.jobNext.disabled,true);
  planned.push(response(200,{items:[{
    job_id:'job-suspect',status:'running',phase:'agent_execution'
  }],limit:20,offset:0,status:'failed'}));
  fire('listJobsBtn');
  await tick();
  assert.equal(elements.jobRows.children.length,0,
    'must reject a server response inconsistent with selected status');
  assert.match(elements.jobListMessage.textContent,/無法取得/);
  elements.jobStatusFilter.value = '';
  fire('jobStatusFilter','change');

  // Switching identity during GET aborts and clears old owner history.
  let releaseHistory;
  planned.push(new Promise(resolve => {releaseHistory=resolve;}));
  fire('listJobsBtn');
  await tick();
  const signal=calls.at(-1).opts.signal;
  assert.equal(signal.aborted,false);
  elements.authToken.value='new-owner';
  fire('authToken','input');
  assert.equal(signal.aborted,true);
  assert.equal(elements.jobRows.children.length,0);
  assert.equal(elements.progressCard.hidden,true);
  releaseHistory(response(200,{items:[{job_id:'job-history-A',status:'completed',phase:'completed'}],limit:20,offset:0,status:null}));
  await tick();  // settle the old fetch after the account-change abort.
  assert.equal(elements.jobRows.children.length,0);

  // Real status advertises exact-owner checkpoint availability; sidecar cannot unlock Word.
  elements.jobId.value = 'job-deep';
  const deep = (status, phase) => ({...progress('job-deep',status,phase), nround_progress_available:true});
  const receipt = (status) => ({schema:'sraf_nround_owned_progress_v1', report_job_status:status,
    state:'RUNNING',phase:'SEARCHING',round_number:2,completed_rounds:1,es_calls_this_round:3,
    termination:'NONE',private:'DO NOT RENDER'});
  planned.push(response(200, deep('running','agent_execution')), response(200, receipt('running')));
  fire('watchBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/job-deep/nround-progress');
  assert.equal(calls.at(-1).opts.headers.Authorization,'Bearer new-owner');
  assert.match(elements.nroundProgress.textContent,/已完成 1 輪/);
  assert.match(elements.nroundProgress.textContent,/正在搜尋相關資料/);
  assert.match(elements.jobTiming.textContent,/尚無可靠預估/);
  assert.doesNotMatch(elements.nroundProgress.textContent,/DO NOT RENDER/);
  assert.equal(elements.downloadBtn.hidden,true);
  async function nextDeep(job, sidecar) {
    const [key, scheduled] = [...timers][0];
    timers.delete(key);
    planned.push(response(200, job), response(200, sidecar));
    scheduled.fn();
    await tick();
  }
  await nextDeep(deep('running','agent_execution'), {...receipt('running'),phase:'ASSESSING'});
  assert.match(elements.nroundProgress.textContent,/正在評估本輪證據/);
  await nextDeep(deep('running','agent_execution'), {...receipt('running'),phase:'PLANNING'});
  assert.match(elements.nroundProgress.textContent,/正在規劃下一輪/);
  const stopped = {...receipt('running'),state:'RETRIEVAL_STOPPED',phase:'TERMINAL',termination:'SUFFICIENT'};
  await nextDeep(deep('running','agent_execution'), stopped);
  assert.match(elements.nroundProgress.textContent,/證據達到目前檢索停止條件/);
  assert.match(elements.nroundProgress.textContent,/不等於 Word 已完成/);
  assert.equal(elements.downloadBtn.hidden,true);
  await nextDeep(deep('running','docx_export'), stopped);
  assert.match(elements.nroundProgress.textContent,/正在產製 Word 文件/);
  assert.equal(elements.downloadBtn.hidden,true);
  await nextDeep(deep('running','finalizing'), {...stopped,termination:'DO NOT RENDER'});
  assert.match(elements.nroundProgress.textContent,/正在寫入與驗證文件/);
  assert.match(elements.nroundProgress.textContent,/檢索停止原因：未確認/);
  assert.doesNotMatch(elements.nroundProgress.textContent,/DO NOT RENDER/);
  assert.equal(elements.downloadBtn.hidden,true);
  const [deepTimer, deepScheduled] = [...timers][0];
  timers.delete(deepTimer);
  planned.push(response(200, deep('running','agent_execution')), response(200, receipt('completed')));
  deepScheduled.fn();
  await tick();
  assert.match(elements.nroundProgress.textContent,/無法確認/);
  assert.equal(elements.downloadBtn.hidden,true);
  // Identity switch during optional progress GET discards the old result.
  const [nextTimer, nextScheduled] = [...timers][0];
  timers.delete(nextTimer);
  let releaseDeep;
  planned.push(response(200, deep('running','agent_execution')),new Promise(resolve=>{releaseDeep=resolve;}));
  nextScheduled.fn();
  await tick();
  assert.equal(typeof releaseDeep,'function');
  elements.authToken.value='last-owner';
  fire('authToken','input');
  releaseDeep(response(200,receipt('running')));
  await tick();
  assert.equal(elements.nroundProgress.hidden,true);
  assert.equal(elements.nroundProgress.textContent,'');
  // Pair availability is probed once, not during every 3-second poll.
  elements.jobId.value = 'job-paired';
  const paired = (status, phase) => ({...progress('job-paired',status,phase), execution_mode:'adaptive_multiround'});
  planned.push(response(200, paired('queued','queued')), response(200,{available:true}));
  fire('watchBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/job-paired/initial-report?detail=true');
  assert.equal(elements.initialDownloadBtn.hidden,false);
  assert.equal(elements.downloadBtn.hidden,true);
  const pairTimer = [...timers].find(([,t]) => t.delay === 3000);
  assert.ok(pairTimer);
  timers.delete(pairTimer[0]);
  planned.push(response(200, paired('failed','failed')));
  pairTimer[1].fn();
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/job-paired');
  assert.equal(elements.initialDownloadBtn.hidden,false);
  assert.equal(elements.downloadBtn.hidden,true);
  planned.push(response(200,null,'attachment; filename="initial-report.docx"'));
  await fire('initialDownloadBtn');
  assert.equal(calls.at(-1).url,'/v1/report/jobs/job-paired/initial-word');
  assert.equal(downloadedNames.at(-1),'initial-report.docx');
  planned.push(response(404,null));
  await fire('initialDownloadBtn');
  assert.equal(elements.initialDownloadBtn.hidden,true);
  // Terminal completed pair can expose both independent downloads.
  planned.push(response(200, paired('completed','completed')),response(200,{available:true}));
  fire('watchBtn');
  await tick();
  assert.equal(elements.initialDownloadBtn.hidden,false);
  assert.equal(elements.downloadBtn.hidden,false);
  assert.match(elements.downloadBtn.textContent,/智慧深度/);
  let lateInitial;
  planned.push(new Promise(resolve=>{lateInitial=resolve;}));
  const before=downloadClicks;
  const pendingInitial=fire('initialDownloadBtn');
  await tick();
  elements.authToken.value='changed-again';
  fire('authToken','input');
  lateInitial(response(200,null));
  await pendingInitial;
  assert.equal(downloadClicks,before);
  assert.equal(elements.initialDownloadBtn.hidden,true);
  assert.equal(elements.downloadBtn.hidden,true);
  // A stale availability response after switching identity cannot unlock V1.
  let lateAvailability;
  planned.push(response(200, paired('completed','completed')), new Promise(resolve=>{lateAvailability=resolve;}));
  fire('watchBtn');
  await tick();
  elements.authToken.value='other-account';
  fire('authToken','input');
  lateAvailability(response(200,{available:true}));
  await tick();
  assert.equal(elements.initialDownloadBtn.hidden,true);
  assert.equal(elements.initialReportStatus.hidden,true);
  planned.push(response(200, paired('completed','completed')), response(200,{available:false}));
  fire('watchBtn');
  await tick();
  assert.equal(elements.initialDownloadBtn.hidden,true);
  assert.equal(elements.downloadBtn.hidden,false);
  for (const [retention, expected] of [
    ['reference_only', /已有初報關聯/],
    ['no_verified_reference', /尚無可核實/],
    ['unverified', /無法驗證/],
  ]) {
    planned.push(response(200, paired('completed','completed')), response(200,{available:false,retention}));
    fire('watchBtn');
    await tick();
    assert.equal(elements.initialDownloadBtn.hidden,true);
    assert.equal(elements.downloadBtn.hidden,false);
    assert.match(elements.initialReportStatus.textContent,expected);
  }
  planned.push(response(200, paired('completed','completed')), response(200,{available:true,retention:'reference_only'}));
  fire('watchBtn');
  await tick();
  assert.equal(elements.initialDownloadBtn.hidden,true);
  assert.equal(elements.downloadBtn.hidden,false);
  // Standalone history shares the same page, never invents a Job.
  elements.historyKind.value = 'initial';
  fire('historyKind','change');
  assert.equal(elements.jobStatusFilter.disabled,true);
  const iid = 'ini_' + 'a'.repeat(64);
  const entry = {report_id:iid,created_at:'2026-12-13T00:00:00+00:00',
    execution_mode:'ordinary',retention:'metadata_only',display_title:'國際能源供應情勢',prompt:'DO NOT SHOW'};
  const archivePage = {items:[entry],limit:20,offset:0,has_more:false};
  planned.push(response(200,archivePage));
  fire('listJobsBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/initial-reports?limit=20&offset=0&include_titles=true');
  assert.equal(elements.jobRows.children[0].children[0].textContent,'國際能源供應情勢 · '+iid);
  assert.match(elements.jobRows.children[0].children[2].textContent,/下載時驗證/);
  assert.doesNotMatch(JSON.stringify(elements.jobRows.children),/DO NOT SHOW/);
  const archivedButton = elements.jobRows.children[0].children[4].children[0];
  planned.push(response(200,null,'attachment; filename="initial-report.docx"'));
  await archivedButton.handlers.click();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/initial-reports/'+iid+'/word');
  assert.equal(downloadedNames.at(-1),'initial-report.docx');
  let releaseArchive;
  planned.push(new Promise(resolve=>{releaseArchive=resolve;}));
  const archiveClicks = downloadClicks;
  const pendingArchive = archivedButton.handlers.click();
  await tick();
  elements.historyKind.value = 'jobs';
  fire('historyKind','change');
  releaseArchive(response(200,null));
  await pendingArchive;
  assert.equal(downloadClicks,archiveClicks);
  assert.equal(elements.jobRows.children.length,0);
  assert.equal(elements.jobStatusFilter.disabled,false);
  const previousCalls=calls.length;
  await archivedButton.handlers.click();
  assert.equal(calls.length,previousCalls);
  elements.historyKind.value='initial';
  fire('historyKind','change');
  let releaseArchiveList;
  planned.push(new Promise(resolve=>{releaseArchiveList=resolve;}));
  fire('listJobsBtn');
  await tick();
  elements.authToken.value='new-owner';
  fire('authToken','input');
  releaseArchiveList(response(200,archivePage));
  await tick();
  assert.equal(elements.jobRows.children.length,0);
  planned.push(response(200,{...archivePage,items:[{...entry,report_id:'invalid'}]}));
  fire('listJobsBtn');
  await tick();
  assert.equal(elements.jobRows.children.length,0);
  // Search is a read-only POST, no keyword in URL and no unfiltered fallback.
  elements.historyKeyword.value='能源%_';
  fire('historyKeyword','input');
  planned.push(response(200,{...archivePage,search_applied:true}));
  fire('listJobsBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/initial-reports/search');
  assert.equal(calls.at(-1).opts.method,'POST');
  assert.deepEqual(JSON.parse(calls.at(-1).opts.body),{keyword:'能源%_',limit:20,offset:0,status:null});
  assert.equal(elements.jobRows.children.length,1);
  planned.push(response(200,archivePage));
  fire('listJobsBtn');
  await tick();
  assert.equal(elements.jobRows.children.length,0);
  elements.historyKind.value='jobs';
  fire('historyKind','change');
  elements.jobStatusFilter.value='failed';
  fire('jobStatusFilter','change');
  planned.push(response(200,{items:[],limit:20,offset:0,status:'failed',search_applied:true}));
  fire('listJobsBtn');
  await tick();
  assert.equal(calls.at(-1).url,'/v1/report/jobs/history-search');
  assert.deepEqual(JSON.parse(calls.at(-1).opts.body),{keyword:'能源%_',limit:20,offset:0,status:'failed'});
  elements.authToken.value='third-owner';
  fire('authToken','input');
  assert.equal(elements.historyKeyword.value,'');
  console.log('Report Job UI behavior PASS: owner-scope headers, live phases, terminal stops, errors, download and token change');
})().catch(err => { console.error(err); process.exitCode = 1; });
