'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const assets = path.join(__dirname, '..', 'sra_api', 'static');
const origin = 'https://sraf-writing.fixture.test';
const types = {'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css'};

async function main() {
  const output = process.argv[2];
  assert.ok(output, 'Pass a directory for GUI evidence.');
  fs.mkdirSync(output, {recursive:true});
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN, headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1240,height:1000}});
    const defaults = {detail:'standard', structure:'automatic', presentation:'mixed', instructions:''};
    let profile = {};
    const submissions = [];
    const replayRequests = [];
    let replaySubmitted = false;
    const sourceSummary = {writing:{...defaults, instructions:'原版指令'}, model:'fixture-model', timeout_seconds:30,
      candidate_evidence:520, selected_evidence:120, input_evidence:120, appendix_evidence:120,
      evidence_limit:120, candidate_sources:50, input_sources:24,
      selection_omissions:{count_omitted:400}, elapsed_seconds:4.5, input_tokens:800, output_tokens:100,
      requested_output_tokens:null, stop_reason:'stop', truncated:false};
    const revisedSummary = {...sourceSummary, writing:{...defaults, detail:'complete'},
      elapsed_seconds:5, output_tokens:120, stop_reason:'length', truncated:true};
    const candidateSummary = {...revisedSummary, evidence_limit:500, selected_evidence:500,
      input_evidence:276, appendix_evidence:276, input_sources:44, input_tokens:15300,
      requested_output_tokens:4096, context_tokens:32768,
      selection_omissions:{count_omitted:20, duplicate_omitted:15, note_budget_omitted:9,
        content_omitted:0, context_omitted:200}};
    const failures = [];
    page.on('pageerror', error => failures.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      assert.equal(url.origin, origin);
      const pathname = url.pathname;
      const send = (json, status=200) => route.fulfill({status,json});
      if (pathname === '/v1/auth/me') return send({user:{username:'fixture-reader',role:'data_reader'}});
      if (pathname === '/v1/report/writing-profile') {
        assert.equal(request.headers().authorization, 'Bearer fixture-token');
        if (request.method() === 'PUT') profile = request.postDataJSON();
        if (request.method() === 'DELETE') profile = {};
        return send({profile, defaults, effective:{...defaults,...profile}});
      }
      if (pathname === '/v1/report/jobs') {
        if (request.method() === 'POST') {
          submissions.push(request.postDataJSON());
          return send({job_id:'report_fixture'},202);
        }
        return send({items:[],limit:20,offset:0,has_more:false});
      }
      if (pathname === '/v1/report/jobs/original' || pathname === '/v1/report/jobs/version' ||
          ['/legacy', '/without-candidates', '/candidate-version'].some(tail => pathname === '/v1/report/jobs' + tail)) {
        return send({job_id:path.basename(pathname), status:'completed', progress:{phase:'completed'},
          ...(pathname.endsWith('/version') ? {execution_mode:'fixed_evidence'} : {}),
          ...(pathname.endsWith('/candidate-version') ? {execution_mode:'same_candidates'} : {})});
      }
      if (pathname === '/v1/report/jobs/original/regeneration' && request.method() === 'POST') {
        replayRequests.push({key:request.headers()['idempotency-key'], body:request.postDataJSON()});
        if (replayRequests.length === 1) return route.abort();
        replaySubmitted = true;
        return send({job_id:request.postDataJSON().mode === 'same_candidates' ? 'candidate-version' : 'version'},202);
      }
      if (pathname.endsWith('/regeneration')) {
        const id = pathname.split('/').at(-2);
        return send(id === 'legacy' ? {status:'snapshot_unavailable'} : {
          status:'available', root_job_id:'original', selected_job_id:id, selected_status:'completed',
          original:sourceSummary, selected:({'version':revisedSummary,'candidate-version':candidateSummary})[id] || sourceSummary,
          candidate_comparison:{status:id === 'without-candidates' ? 'missing' : 'available',max_evidence_limit:500},
          versions:replaySubmitted ? [{job_id:'version',status:'completed'}] : [],
        });
      }
      if (/^\/v1\/report\/jobs\/(original|version|candidate-version)\/word$/.test(pathname)) {
        assert.equal(request.headers().authorization,'Bearer fixture-token');
        return route.fulfill({status:200, body:'offline Chromium download fixture',
          contentType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'});
      }
      if (pathname === '/v1/report/jobs/report_fixture') return send({
        job_id:'report_fixture', status:'queued', progress:{phase:'queued'}
      });
      if (pathname === '/report-jobs' || pathname.startsWith('/static/')) {
        const name = pathname === '/report-jobs' ? 'report_jobs.html' : path.basename(pathname);
        return route.fulfill({path:path.join(assets,name),contentType:types[path.extname(name)]});
      }
      if (pathname === '/favicon.ico') return route.fulfill({status:204});
      throw new Error('Unexpected fixture request: ' + pathname);
    });
    await page.addInitScript(() => localStorage.setItem('sra_editor_token','fixture-token'));
    await page.goto(origin + '/report-jobs');
    const saved = page.locator('#writingProfile');
    const once = page.locator('#writingOnce');
    const expectText = async (locator, text) => {
      await locator.getByText(text, {exact:false}).waitFor();
    };

    await saved.locator('summary').click();
    await saved.getByLabel('詳細程度').selectOption('complete');
    await saved.getByLabel('報告章節').selectOption('timeline');
    await saved.getByLabel('呈現形式').selectOption('tables');
    await saved.getByLabel('自訂撰寫指令').check();
    await saved.getByLabel('撰寫指令', {exact:true}).fill('呈現交叉影響並說明限制 <em>原文</em>');
    await saved.getByRole('button',{name:'預覽偏好'}).click();
    await expectText(saved, '完整 · 按時間整理 · 適合時用表格');
    assert.equal(await saved.locator('.writing-result em').count(), 0);
    await saved.screenshot({path:path.join(output,'849-profile-preview.png')});
    await saved.getByRole('button',{name:'儲存偏好'}).click();
    await expectText(saved, '已儲存。');
    assert.equal(profile.detail, 'complete');

    await page.reload();
    await saved.locator('summary').click();
    await page.waitForFunction(() =>
      document.querySelector('#writingProfile [name="detail"]').value === 'complete');
    await once.locator('summary').click();
    await once.getByLabel('詳細程度').selectOption('concise');
    await once.getByLabel('自訂撰寫指令').check();
    await once.getByRole('button',{name:'預覽本次偏好'}).click();
    await expectText(once, '精簡 · 按時間整理 · 適合時用表格');
    await expectText(once, '沒有自訂撰寫指令');
    await page.getByLabel('報告需求').fill('整理港務與能源演練的重點。');
    await page.locator('[aria-labelledby="createTitle"]').screenshot({path:path.join(output,'849-once-preview.png')});
    await page.getByRole('button',{name:'建立並追蹤'}).click();
    await page.waitForFunction(() => !document.getElementById('writingOnce').open);
    assert.deepEqual(submissions, [{
      prompt:'整理港務與能源演練的重點。', report_preferences:{detail:'concise',instructions:''}
    }]);
    assert.equal(profile.detail, 'complete');
    await saved.getByRole('button',{name:'恢復系統預設'}).click();
    await expectText(saved, '已恢復系統預設。');
    await saved.getByRole('button',{name:'預覽偏好'}).click();
    await expectText(saved, '標準 · 依內容安排 · 段落與表格並用');
    await saved.screenshot({path:path.join(output,'849-profile-reset.png')});
    assert.deepEqual(profile,{});
    const watch = async id => {
      await page.locator('#jobId').fill(id);
      await page.getByRole('button',{name:'查詢並追蹤'}).click();
      await page.locator('#writingRegeneration summary').waitFor();
    };
    await page.getByRole('button',{name:'停止更新'}).click();
    await watch('legacy');
    const regeneration = page.locator('#writingRegeneration');
    await regeneration.locator('summary').first().click();
    await expectText(regeneration, '這份報告缺少完整的模型輸入快照');
    await regeneration.screenshot({path:path.join(output,'849-replay-unavailable.png')});
    await watch('original');
    await regeneration.locator('summary').first().click();
    await regeneration.locator('#regenerateReportBtn').waitFor();
    await regeneration.getByLabel('詳細程度').selectOption('complete');
    await regeneration.getByLabel('自訂撰寫指令').uncheck();
    await regeneration.screenshot({path:path.join(output,'849-replay-form.png')});
    await regeneration.getByRole('button',{name:'重新生成報告',exact:true}).click();
    await expectText(regeneration, '重試會沿用同一份請求');
    await regeneration.getByRole('button',{name:'重新生成報告',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#jobId').value === 'version');
    await regeneration.locator('summary').first().click();
    await expectText(regeneration, '達到長度上限');
    assert.deepEqual(replayRequests[0], replayRequests[1]);
    assert.equal(replayRequests[1].body.report_preferences.detail,'complete');
    assert.equal(replayRequests[1].body.report_preferences.instructions,'');
    await regeneration.screenshot({path:path.join(output,'849-replay-comparison.png')});
    for (const label of ['下載原始 Word','下載所選版本的 Word']) {
      const downloaded = page.waitForEvent('download');
      await regeneration.getByRole('button',{name:label,exact:true}).click();
      assert.match((await downloaded).suggestedFilename(),/\.docx$/);
      await page.waitForFunction(() => !document.querySelector('#downloadBtn').disabled);
    }
    await watch('without-candidates');
    await regeneration.locator('summary').first().click();
    await expectText(regeneration, '這份報告未保存完整的候選片段');
    await page.waitForFunction(() => document.querySelector('#regenerationMode option[value="same_candidates"]').disabled);

    await watch('original');
    await regeneration.locator('summary').first().click();
    const mode = regeneration.getByLabel('證據用法');
    await mode.selectOption('same_candidates');
    const limit = regeneration.getByLabel('這次最多選取幾段');
    await limit.fill('501');
    await regeneration.getByRole('button',{name:'重新生成報告',exact:true}).click();
    assert.equal(replayRequests.length,2);
    await limit.fill('500');
    await regeneration.screenshot({path:path.join(output,'849-candidate-form.png')});
    await regeneration.getByRole('button',{name:'重新生成報告',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#jobId').value === 'candidate-version');
    assert.equal(replayRequests[2].body.mode,'same_candidates');
    assert.equal(replayRequests[2].body.evidence_limit,500);
    await regeneration.locator('summary').first().click();
    await expectText(regeneration, '模型輸入空間不足 200 段');
    const advanced = regeneration.locator('#regenerationComparison details');
    assert.equal(await advanced.getAttribute('open'),null);
    await regeneration.screenshot({path:path.join(output,'849-candidate-comparison.png')});
    await advanced.locator('summary').click();
    await expectText(advanced, '32768');
    const downloaded = page.waitForEvent('download');
    await regeneration.getByRole('button',{name:'下載所選版本的 Word',exact:true}).click();
    assert.match((await downloaded).suggestedFilename(),/\.docx$/);
    assert.deepEqual(failures,[]);
    console.log('Report writing Chromium fixture passed.');
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
