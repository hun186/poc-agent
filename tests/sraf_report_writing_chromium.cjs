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
