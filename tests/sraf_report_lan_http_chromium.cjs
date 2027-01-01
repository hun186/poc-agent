'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const {chromium} = require('playwright');

const output = process.argv[2];
const baseline = process.argv[3];
const assets = baseline || path.join(__dirname, '..', 'sra_api', 'static');
const host = Object.values(os.networkInterfaces()).flat().find(item =>
  item.family === 'IPv4' && !item.internal)?.address;
const fixtureToken = 'lan-fixture-session';
const user = {username:'lan-reader',role:'data_reader'};
const defaults = {detail:'standard',structure:'automatic',presentation:'mixed',instructions:''};
const summary = {writing:defaults,input_evidence:12,candidate_evidence:17};
const type = {'.js':'application/javascript','.html':'text/html; charset=utf-8','.css':'text/css'};
const create = [], replay = [], jobs = new Map(), failures = [], planned = [];
let next = 0;

async function serve(req, res) {
  const pathname = new URL(req.url, 'http://fixture.invalid').pathname;
  const send = (body, status = 200) => {
    res.writeHead(status, {'Content-Type':'application/json'});
    res.end(JSON.stringify(body));
  };
  const read = async () => {
    let raw = '';
    for await (const part of req) raw += part.toString();
    return raw;
  };
  if (pathname === '/v1/auth/login') {
    assert.equal(JSON.parse(await read()).username,user.username);
    return send({access_token:fixtureToken,user});
  }
  if (pathname === '/v1/auth/me') {
    assert.equal(req.headers.authorization,'Bearer ' + fixtureToken);
    return send({user});
  }
  if (pathname === '/v1/report/writing-profile') return send({defaults,effective:defaults,profile:{}});
  if (pathname === '/v1/report/jobs' && req.method === 'GET') return send({
    items:[...jobs.values()].map(job_id => ({job_id,status:'completed',phase:'completed'})),
    limit:20, offset:0, status:null, has_more:false
  });
  if (req.method === 'POST' && (pathname === '/v1/report/jobs' || pathname.endsWith('/regeneration'))) {
    assert.equal(req.headers.authorization,'Bearer ' + fixtureToken);
    const body = await read();
    const key = req.headers['idempotency-key'];
    assert.match(key, /^(sraf-report-)?[0-9a-f]{32}$/);
    const requests = pathname === '/v1/report/jobs' ? create : replay;
    requests.push({key,body});
    const plan = requests === create ? planned.shift() : null;
    if (plan?.hold) await plan.hold;
    if (plan?.status && plan.status !== 500) return send({detail:'fixture internal detail'},plan.status);
    if (!jobs.has(key)) jobs.set(key,'lan-job-' + ++next);
    if (plan?.disconnect) {
      // Commit response headers before severing the connection so Chromium
      // reports a truncated response, even with a reused HTTP connection.
      res.writeHead(202, {'Content-Type':'application/json','Content-Length':256});
      res.write('{"job_id":');
      setTimeout(() => res.destroy(),50);
      return;
    }
    if (plan?.status === 500) return send({detail:'fixture internal detail'},500);
    return send({job_id:jobs.get(key)},202);
  }
  if (pathname.endsWith('/regeneration')) {
    const id = pathname.split('/').at(-2);
    return send({status:'available',candidate_comparison:{status:'available',max_evidence_limit:500},
      original:summary,selected:summary,root_job_id:id,selected_job_id:id,versions:[]});
  }
  if (pathname.startsWith('/v1/report/jobs/')) return send({
    job_id:path.basename(pathname),status:'completed',progress:{phase:'completed'}
  });
  if (pathname === '/v1/editor/indexes') return send({indexes:['fixture'],default_index:'fixture'});
  if (pathname === '/v1/editor/form-config') return send({fields:[],defaults:{}});
  if (pathname.startsWith('/v1/')) return send({items:[],rows:[],hits:[],enabled:false});
  const name = ({'/editor':'editor.html','/report-jobs':'report_jobs.html'})[pathname] ||
    (/^\/static\/[A-Za-z0-9_.-]+$/.test(pathname) && path.basename(pathname));
  if (!name || !fs.existsSync(path.join(assets,name))) {
    res.writeHead(404);
    return res.end();
  }
  let content = fs.readFileSync(path.join(assets,name));
  if (name === 'sraf_web_session.js') {
    content = content.toString().replace('/* deployment policy */ false','/* deployment policy */ true');
  }
  res.writeHead(200, {'Content-Type':type[path.extname(name)] || 'application/octet-stream'});
  res.end(content);
}

async function main() {
  assert.ok(output && host, 'A non-loopback IPv4 interface and evidence directory are required');
  fs.mkdirSync(output,{recursive:true});
  const server = http.createServer((req,res) => serve(req,res).catch(error => {
    failures.push(error.message);
    res.destroy();
  }));
  await new Promise((resolve, reject) => server.once('error',reject).listen(0,host,resolve));
  const origin = 'http://' + host + ':' + server.address().port;
  let browser;
  try {
    browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN, headless:true, args:['--no-proxy-server']});
    const page = await browser.newPage({viewport:{width:1100,height:800}});
    page.setDefaultTimeout(8000);
    page.on('pageerror', error => failures.push(error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    async function login() {
      const response = await page.goto(origin + '/editor');
      assert.equal(response.status(),200, 'Editor fixture did not load: ' + (await page.title()));
      await page.locator('#authUsername').fill(user.username);
      await page.locator('#authPassword').fill('fixture-password');
      await page.locator('#loginBtn').click();
      await page.locator('#mainNav').waitFor();
      await page.goto(origin + '/report-jobs');
      await page.locator('#reportAuthUser').getByText(/已登入/).waitFor();
    }
    await login();
    const context = await page.evaluate(() => ({
      secure:isSecureContext, uuid:typeof crypto.randomUUID,
      fallback:typeof crypto.getRandomValues, plaintextBlocked:!window.SrafSession.canSend(),
      consent:sessionStorage.getItem('sraf_http_consent')
    }));
    assert.deepEqual(context,{secure:false,uuid:'undefined',fallback:'function',plaintextBlocked:false,consent:null});
    const demand = page.getByLabel('報告需求');
    const submit = page.getByRole('button',{name:'建立並追蹤',exact:true});
    const section = page.locator('[aria-labelledby="createTitle"]');
    if (baseline) {
      await demand.fill('驗收用報告需求');
      await submit.click();
      await page.locator('#message').getByText('瀏覽器沒有安全的隨機識別碼功能',{exact:false}).waitFor();
      assert.equal(create.length,0);
      await page.screenshot({path:path.join(output,'881-before.png'),fullPage:true});
      console.log('Baseline: secureContext=false, randomUUID=undefined, getRandomValues=function, POST count=0');
      return;
    }
    const notice = section.locator('#createMessage');
    let release;
    planned.push({hold:new Promise(resolve => {release = resolve;})});
    await demand.fill('驗收用報告需求');
    await submit.click();
    await notice.getByText('正在送出',{exact:false}).waitFor();
    assert.equal(await submit.isDisabled(),true);
    release();
    await notice.getByText('已建立報告任務',{exact:false}).waitFor();
    await page.locator('#message').getByText('報告已完成',{exact:false}).waitFor();
    assert.equal(create.length,1);
    assert.match(await page.locator('#jobId').inputValue(),/^lan-job-/);
    await section.screenshot({path:path.join(output,'881-create-success.png')});
    await page.getByRole('button',{name:'讀取我的報告紀錄'}).click();
    await page.locator('#jobRows').getByText('lan-job-1',{exact:false}).waitFor();

    for (const [status, message] of [[403,'沒有建立報告的權限'],[409,'衝突'],[422,'檢查報告需求與檔名']]) {
      planned.push({status});
      await demand.fill('錯誤演練 ' + status);
      await submit.click();
      await notice.getByText(message,{exact:false}).waitFor();
      assert.match(await notice.textContent(),new RegExp('HTTP ' + status));
      assert.doesNotMatch(await notice.textContent(),/fixture internal detail/);
      assert.equal(await demand.inputValue(),'錯誤演練 ' + status);
      assert.equal(await section.getByRole('button',{name:'重試送出'}).isHidden(),true);
    }
    for (const plan of [{status:500},{disconnect:true}]) {
      planned.push(plan);
      await demand.fill('原請求重試');
      await submit.click();
      await notice.getByText(plan.status ? 'HTTP 500' : '網路中斷',{exact:false}).waitFor();
      await section.screenshot({path:path.join(output,plan.status ? '881-http500.png' : '881-network-retry.png')});
      assert.equal(await demand.isDisabled(),true);
      const before = jobs.size;
      await section.getByRole('button',{name:'重試送出'}).click();
      await notice.getByText('已建立報告任務',{exact:false}).waitFor();
      assert.deepEqual(create.at(-1),create.at(-2));
      assert.equal(jobs.size,before);
    }
    planned.push({status:401});
    await demand.fill('登入失效演練');
    await submit.click();
    await notice.getByText('登入已失效，請重新登入',{exact:false}).waitFor();
    await page.locator('#reportAuthUser').getByText('未登入',{exact:true}).waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('sra_editor_token')),null);
    assert.equal(await section.getByRole('button',{name:'重試送出'}).isHidden(),true);

    await login();
    const regeneration = page.locator('#writingRegeneration');
    for (const mode of ['fixed_input','same_candidates']) {
      await page.locator('#jobId').fill('source-job');
      await page.getByRole('button',{name:'查詢並追蹤',exact:true}).click();
      await regeneration.locator('summary').first().click();
      await regeneration.getByLabel('證據用法').selectOption(mode);
      const before = replay.length;
      if (mode === 'same_candidates') await regeneration.getByLabel('這次最多選取幾段').fill('300');
      await regeneration.getByRole('button',{name:'重新生成報告',exact:true}).click();
      await page.waitForFunction(() => document.querySelector('#jobId').value.startsWith('lan-job-'));
      assert.equal(replay.length,before + 1);
      assert.equal(JSON.parse(replay.at(-1).body).mode || 'fixed_input',mode);
      if (mode === 'same_candidates') assert.equal(JSON.parse(replay.at(-1).body).evidence_limit,300);
    }
    assert.equal(new Set(replay.map(item => item.key)).size,2);
    assert.deepEqual(failures,[]);
    console.log('Non-loopback trusted HTTP: login, create, 401/403/409/422/500, network retry, fixed and candidate replay passed.');
  } finally {
    await browser?.close();
    await new Promise(resolve => server.close(resolve));
  }
}

main().catch(error => {console.error(error); process.exitCode = 1;});
