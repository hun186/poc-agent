'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const assets = path.join(__dirname, '..', 'sra_api', 'static');
const origin = 'https://sraf-settings.fixture.test';
const types = {'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css'};
const api = '/v1/system-settings';
const row = (category, name, label, fallback, value = fallback) => ({
  category, name, label, default:fallback, value, state:'ok', purpose:'配置示例',
  limits:'預覽範圍以伺服器為準', timing:'修改部署設定後重新啟動。', consumer:'agent/report_agent.py'
});
const settings = [
  row('證據處理','REPORT_MAX_EVIDENCE_SNIPS','選入報告模型的片段上限',120,250),
  row('證據處理','REPORT_MAX_EVIDENCE_SNIPS_FRONTEND','介面保留片段的設定值',150),
  row('證據處理','REPORT_EV_NOTE_CHAR_LIMIT','每段內容字元上限',0),
  row('證據處理','REPORT_EV_TITLE_CHAR_LIMIT','每段標題字元上限',0),
  row('證據處理','REPORT_EV_NOTE_TOTAL_BUDGET','所有片段內容的總字元預算',0),
  row('選用 SQL 功能','REQUIREMENT_PIPELINE_ENABLED','外部要項來源與快照','停用'),
  row('模型與資源','ES_TIMEOUT','ES 用戶端逾時（秒）',30),
];
const apiFixture = {
  settings, report_counts:{ordinary:250, deep:250, restricted:120, frontend:250},
  source_order:'程序環境 → .env.local → 程式預設',
  arc:{features:{SRAF_ARC_RANK:{status:'disabled'}}}
};

async function main() {
  const output = process.argv[2];
  assert.ok(output, 'Pass a directory for GUI evidence.');
  fs.mkdirSync(output, {recursive:true});
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN, headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1270,height:1040}});
    const requests = [];
    const errors = [];
    let authorized = true;
    let rejectSave = false;
    let revision = 'missing';
    const stored = {};
    const evidenceRows = settings.slice(0, 5);
    const effective = Object.fromEntries(evidenceRows.map(row => [row.name,row.value]));
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      assert.equal(url.origin,origin);
      const pathname = url.pathname;
      if (pathname === api || pathname.startsWith(api + '/')) {
        requests.push(request.method());
        assert.equal(request.headers().authorization,'Bearer gui-fixture');
        if (!authorized) return route.fulfill({status:403,json:{}});
        if (pathname === api) {
          const fields = Object.fromEntries(evidenceRows.map(row => [
            row.name, {saved:stored[row.name] ?? null, saved_state:row.name in stored ? 'set' : 'unset',
              source:'default', pending:row.name in stored && stored[row.name] !== row.value, overridden:false}
          ]));
          const consistency = Object.values(fields).some(value => value.pending) ? 'different' : 'matching';
          return route.fulfill({json:{...apiFixture, report_evidence:{writable:true, revision, fields},
            processes:[{name:'api', status:'ready', values:effective, consistency},
              {name:'report_job', status:'ready', values:effective, consistency},
              {name:'schedule', status:'disabled', values:null, consistency:'not_applicable'}]}});
        }
        if (request.method() === 'PUT') {
          if (rejectSave) return route.fulfill({status:503,json:{}});
          const payload = request.postDataJSON();
          assert.equal(payload.revision,revision);
          Object.assign(stored,payload.settings);
          revision = 'a'.repeat(64);
          return route.fulfill({json:{status:'saved'}});
        }
        const changes = request.postDataJSON();
        assert.equal(changes.REPORT_MAX_EVIDENCE_SNIPS,500);
        return route.fulfill({json:{changes:{REPORT_MAX_EVIDENCE_SNIPS:{from:250,to:500}}, report_counts:{ordinary:500,deep:500,restricted:120,frontend:500},
          frontend_raised:true, restricted_capped:true, overridden:[]}});
      }
      if (pathname === '/system-settings' || pathname.startsWith('/static/')) {
        const name = pathname === '/system-settings' ? 'system_settings.html' : path.basename(pathname);
        return route.fulfill({path:path.join(assets,name),contentType:types[path.extname(name)]});
      }
      if (pathname === '/favicon.ico') return route.fulfill({status:204});
      throw new Error('Unexpected fixture request ' + pathname);
    });
    await page.addInitScript(() => localStorage.setItem('sra_editor_token','gui-fixture'));
    await page.goto(origin + '/system-settings');
    await page.locator('#current-counts').getByText('250 段').first().waitFor();
    const deepCount = page.locator('#current-counts > div').filter({hasText:'多輪深度報告配置目標'});
    assert.equal(await deepCount.locator('strong').textContent(),'250 段');
    assert.equal(await page.locator('#current-counts > div').filter({hasText:'A9 離線重播上限'})
      .locator('strong').textContent(),'120 段');
    await page.screenshot({path:path.join(output,'869-settings.png')});

    await page.getByLabel('分類').selectOption('選用 SQL 功能');
    await page.getByText('外部要項來源與快照').waitFor();
    assert.equal(await page.locator('#settings-rows .setting-row').count(),1);
    await page.getByLabel('分類').selectOption('');
    await page.getByLabel('搜尋設定').fill('逾時');
    assert.equal(await page.locator('#settings-rows .setting-row').count(),1);

    await page.getByText('預覽證據設定變更').click();
    const cap = page.getByLabel('選入報告模型的片段上限', {exact:true});
    await cap.fill('500');
    await page.getByRole('button',{name:'預覽變更'}).click();
    await page.locator('#evidence-output').getByText('500 段').first().waitFor();
    assert.equal(await page.locator('#evidence-output > div').filter({hasText:'多輪深度報告配置目標'})
      .locator('strong').textContent(),'500 段');
    await page.getByText('查看預計變更的欄位').click();
    await page.locator('#evidence-snippet').getByText('REPORT_MAX_EVIDENCE_SNIPS=500',{exact:true}).waitFor();
    await page.locator('.settings-evidence').screenshot({path:path.join(output,'869-evidence-preview.png')});
    await page.getByRole('button',{name:'儲存設定'}).click();
    await page.getByText('已儲存。待重新啟動或受啟動環境覆蓋的欄位已標示。').waitFor();
    assert.equal(stored.REPORT_MAX_EVIDENCE_SNIPS,500);
    await page.locator('#evidence-fields').getByText(/生效 250 · 保存 500 · 預設 120/).waitFor();
    await page.locator('.settings-evidence').screenshot({path:path.join(output,'869-saved-pending.png')});
    await page.getByRole('button',{name:'重新讀取'}).click();
    await page.locator('#evidence-fields').getByText(/生效 250 · 保存 500 · 預設 120/).waitFor();
    await page.getByRole('button',{name:'恢復預設值'}).click();
    assert.equal(await cap.inputValue(),'120');
    assert.equal(await page.locator('#evidence-output').isHidden(),true);
    await page.locator('#current-counts').getByText('250 段').first().waitFor();
    rejectSave = true;
    await page.getByRole('button',{name:'儲存設定'}).click();
    await page.getByText('無法確認儲存結果。請重新讀取設定。').waitFor();
    assert.equal(stored.REPORT_MAX_EVIDENCE_SNIPS,500);
    rejectSave = false;
    await page.getByRole('button',{name:'儲存設定'}).click();
    await page.locator('#evidence-fields').getByText(/生效 250 · 保存 120 · 預設 120/).waitFor();
    assert.equal(stored.REPORT_MAX_EVIDENCE_SNIPS,120);
    assert.deepEqual(requests,['GET','POST','PUT','GET','GET','PUT','PUT','GET']);
    assert.equal(await page.getByRole('link',{name:'管理我的報告撰寫偏好'}).getAttribute('href'),
      '/report-jobs#writing-profile');

    authorized = false;
    await page.reload();
    await page.getByText('目前帳號沒有查閱部署設定的權限。').waitFor();
    assert.equal(await page.locator('#settings-content').isHidden(),true);
    assert.deepEqual(errors,[]);
    console.log('System settings Chromium fixture passed.');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
