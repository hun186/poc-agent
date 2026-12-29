'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const output = process.argv[2];
const baseline = process.argv[3];
const assets = baseline || path.join(__dirname, '..', 'sra_api', 'static');
const origin = 'http://sraf.fixture.test';
const pages = {
  '/editor': 'editor.html', '/system-settings': 'system_settings.html',
  '/excel-to-sql-dashboard': 'excel_to_sql_dashboard.html', '/report-jobs': 'report_jobs.html'
};
const types = {'.html':'text/html; charset=utf-8', '.js':'application/javascript', '.css':'text/css'};
const groupTitles = ['ES 資料庫', '匯入管理', '系統管理', '帳號安全'];

async function main() {
  assert.ok(output, 'Pass a directory for Chromium evidence.');
  fs.mkdirSync(output, {recursive:true});
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN, headless:true});
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({viewport:{width,height:900}, hasTouch:width === 390});
      let user = null;
      await context.route('**/*', async route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin) return route.abort();
        const endpoint = url.pathname;
        const json = (data, status=200) => route.fulfill({json:data,status});
        if (endpoint === '/v1/auth/login') {
          const {username} = route.request().postDataJSON();
          user = {username, role:username === 'admin' ? 'superuser' : 'data_reader'};
          return json({access_token:'fixture-session',user});
        }
        if (endpoint === '/v1/auth/logout') {
          user = null;
          return json({ok:true});
        }
        if (endpoint === '/v1/auth/vercel-preview-login-enabled') return json({enabled:false});
        if (endpoint === '/v1/auth/me') return user ? json({user}) : json({},401);
        if (endpoint === '/v1/auth/users') {
          return user?.role === 'superuser' ? json({users:[{username:'reader',role:'data_reader',status:'active'}]}) : json({},403);
        }
        if (endpoint === '/v1/auth/users/reader/password-reset-token') {
          return user?.role === 'superuser' ? json({reset_token:'fixture-only-reset-value'}) : json({},403);
        }
        if (endpoint === '/v1/editor/indexes') return json({indexes:['fixture'],default_index:'fixture'});
        if (endpoint === '/v1/editor/form-config') return json({fields:[],defaults:{}});
        if (endpoint.startsWith('/v1/')) return json({items:[],rows:[],hits:[]});

        const filename = pages[endpoint] ||
          (/^\/static\/[a-zA-Z0-9_.-]+$/.test(endpoint) && path.basename(endpoint));
        if (!filename || !fs.existsSync(path.join(assets,filename))) return route.fulfill({status:404,body:''});
        if (filename === 'sraf_web_session.js') {
          const body = fs.readFileSync(path.join(assets,filename),'utf8')
            .replace('/* deployment policy */ false','/* deployment policy */ true');
          return route.fulfill({body,contentType:types['.js']});
        }
        return route.fulfill({path:path.join(assets,filename),contentType:types[path.extname(filename)]});
      });
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(origin + '/editor');
      await page.locator('#authUsername').fill('admin');
      await page.locator('#authPassword').fill('fixture-password');
      await page.locator('#loginBtn').click();
      await page.locator('#mainNav').waitFor();
      if (baseline) {
        await page.locator('[data-nav-root="content"]').press('Enter');
        await page.locator('.nav-menu.active summary').first().press('Enter');
        await page.screenshot({path:path.join(output,`before-editor-es-${width}.png`)});
        await page.locator('[data-nav-root="system"]').press('Enter');
        await page.locator('.nav-menu.active summary').press('Enter');
        await page.screenshot({path:path.join(output,`before-editor-system-${width}.png`)});
        await page.goto(origin + '/system-settings');
        await page.getByText('系統管理',{exact:true}).press('Enter');
        await page.screenshot({path:path.join(output,`before-settings-${width}.png`)});
        continue;
      }

      const nav = page.locator('.global-tree-nav').first();
      const groups = nav.locator(':scope > details > summary');
      const roots = nav.locator(':scope > details > summary, :scope > a').filter({hasNotText:'SRAF 帳號／登入'});
      await groups.first().waitFor();
      assert.deepEqual(await groups.allTextContents(), groupTitles);
      const order = await roots.allTextContents();
      const es = groups.first();
      await es.press('Enter');
      const panel = nav.locator('details[open] .global-nav-actions');
      await panel.waitFor();
      const rows = panel.locator('.global-nav-link');
      assert.deepEqual(await rows.allTextContents(), ['搜尋與編輯文件','新增文件','統計與檢核曲線儀表板']);
      const sizes = await rows.evaluateAll(nodes => nodes.map(node => {
        const {left,width,height} = node.getBoundingClientRect();
        return [left,width,height,getComputedStyle(node).textAlign];
      }));
      assert.ok(sizes.every(size => JSON.stringify(size) === JSON.stringify(sizes[0])));
      assert.equal(sizes[0][3], 'start');
      assert.ok(sizes[0][0] >= 12 && sizes[0][0] + sizes[0][1] <= width - 12);
      await page.screenshot({path:path.join(output,`after-editor-es-${width}.png`)});
      await rows.first().focus();
      await page.keyboard.press('Escape');
      assert.equal(await nav.locator('details[open]').count(), 0);
      assert.equal(await es.evaluate(el => el === document.activeElement), true);

      await groups.nth(2).press('Enter');
      assert.deepEqual(await panel.locator('.global-nav-link').allTextContents(), ['系統設定','帳號審核']);
      assert.ok((await panel.boundingBox()).width < 200, 'short account actions use a compact panel');
      await page.screenshot({path:path.join(output,`after-editor-system-${width}.png`)});
      await panel.getByRole('button',{name:'帳號審核'}).click();
      await page.getByRole('button',{name:'產生 reset token'}).click();
      const resetDialog = page.locator('#resetTokenModal');
      await resetDialog.waitFor();
      assert.equal(await resetDialog.evaluate(el => getComputedStyle(el).position), 'fixed');
      assert.equal(await page.locator('#resetTokenModalValue').inputValue(), 'fixture-only-reset-value');
      await page.locator('#closeResetTokenModalBtn').click();
      await groups.nth(2).press('Enter');
      await panel.getByRole('link', {name:'系統設定'}).click();
      await page.waitForURL('**/system-settings');
      assert.deepEqual(await roots.allTextContents(), order);
      await groups.nth(2).press('Enter');
      assert.equal(await panel.locator('a[aria-current="page"]').textContent(), '系統設定');
      await page.screenshot({path:path.join(output,`after-settings-${width}.png`)});

      await groups.nth(1).press('Enter');
      await panel.getByRole('link',{name:'Excel→SQL 匯入查詢儀表板'}).click();
      await page.waitForURL('**/excel-to-sql-dashboard');
      assert.deepEqual(await roots.allTextContents(), order);
      if (width === 390) await groups.nth(3).tap();
      else await groups.nth(3).hover();
      await panel.getByRole('link',{name:'變更密碼'}).click();
      await page.waitForURL('**/editor#account');
      await page.locator('#currentPassword').waitFor();

      await page.locator('#headerLogoutBtn').click();
      await page.locator('#authUsername').fill('reader');
      await page.locator('#authPassword').fill('fixture-password');
      await page.locator('#loginBtn').click();
      await nav.waitFor();
      assert.equal(await nav.getByText('系統管理',{exact:true}).isVisible(),false);
      await groups.nth(1).press('Enter');
      assert.equal(await panel.getByText('任務 JSON 管理',{exact:true}).isVisible(), false);
      assert.deepEqual(errors, []);
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => {console.error(error); process.exitCode=1;});
