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
  settings, report_counts:{ordinary:250, restricted:120, frontend:250},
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
        if (pathname === api) return route.fulfill({json:apiFixture});
        const changes = request.postDataJSON();
        assert.equal(changes.REPORT_MAX_EVIDENCE_SNIPS,500);
        return route.fulfill({json:{changes:{REPORT_MAX_EVIDENCE_SNIPS:{from:250,to:500}}, report_counts:{ordinary:500,restricted:120,frontend:500},
          frontend_raised:true, restricted_capped:true}});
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
    await page.screenshot({path:path.join(output,'869-settings.png')});

    await page.getByLabel('分類').selectOption('選用 SQL 功能');
    await page.getByText('外部要項來源與快照').waitFor();
    assert.equal(await page.locator('.setting-row').count(),1);
    await page.getByLabel('分類').selectOption('');
    await page.getByLabel('搜尋設定').fill('逾時');
    assert.equal(await page.locator('.setting-row').count(),1);

    await page.getByText('預覽證據設定變更').click();
    const cap = page.getByLabel('選入報告模型的片段上限', {exact:true});
    await cap.fill('500');
    await page.getByRole('button',{name:'預覽變更'}).click();
    await page.locator('#evidence-output').getByText('500 段').first().waitFor();
    await page.getByText('查看部署設定寫法').click();
    await page.locator('#evidence-snippet').getByText('REPORT_MAX_EVIDENCE_SNIPS=500',{exact:true}).waitFor();
    await page.locator('.settings-evidence').screenshot({path:path.join(output,'869-evidence-preview.png')});
    await page.getByRole('button',{name:'預覽用值恢復預設'}).click();
    assert.equal(await cap.inputValue(),'120');
    assert.equal(await page.locator('#evidence-output').isHidden(),true);
    await page.locator('#current-counts').getByText('250 段').first().waitFor();
    assert.deepEqual(requests,['GET','POST']);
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
