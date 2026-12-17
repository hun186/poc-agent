'use strict';

// Offline Chromium scenario. The browser uses repository assets and an in-memory
// API fixture. It never reaches an external server or a configured deployment.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const root = path.join(__dirname, '..');
const assets = path.join(root, 'sra_api', 'static');
const output = process.argv[2];
const origin = 'http://sraf.fixture.test';
const profiles = '/v1/requirement-import-profiles';
const sources = '/v1/requirement-sources';
const sets = '/v1/requirement-sets';
const profile = {name:'既有八欄對應', profile_id:'profile', enabled:true, active_version_id:'version'};
const version = {
  profile_id:'profile', profile_version_id:'version', version_number:1,
  profile_sha256:'a'.repeat(64), format:'sql_rows', source_mode:'authoritative_snapshot', status:'approved'
};
const template = require('../config/requirements/import_profile.requirement_demo.sql_rows.v1.example.json');
const mapping = {...template, worksheet:null, mapping:Object.fromEntries(
  Object.entries(template.mapping).map(([key,field]) => [
    key,{aliases:[],required:false,type:'text',match:'normalized',transforms:[],default:null,...field}
  ])
)};
const source = {
  name:'已登記 SQL 來源', source_id:'sql', source_type:'sql_query', source_mode:'authoritative_snapshot',
  source_config:{connection_ref:'reviewed_local', query_ref:'reviewed_items'}, import_profile_id:'profile',
  enabled:true, inventory_origin:'production'
};
const item = {external_item_id:'FIX-01',title:'操作驗證條目',prompt_content:'此為 Chromium 測試資料。'};
const rows = [source,
  {name:'既有測試工作簿',source_id:'fixture',source_type:'manual_upload',enabled:true,inventory_origin:'test'},
  {name:'歷史 E2E 名稱',source_id:'unknown',source_type:'manual_upload',enabled:false,inventory_origin:'unknown'}
];
const packages = [
  {source_id:'fixture',name:'測試要項包',requirement_set_id:'fixture_set',active_snapshot_id:'fixture_snapshot',inventory_origin:'test'}
];
const mediaTypes = {'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css'};

async function main() {
  assert.ok(output, 'Pass a directory for Chromium evidence.');
  fs.mkdirSync(output,{recursive:true});
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_BIN,headless:true});
  try {
    const context = await browser.newContext({viewport:{width:1280,height:960}});
    const calls = [];
    let user, expired = false, failPreview = true;
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      const routePath = url.pathname;
      const respond = (json,status=200) => route.fulfill({status,json});
      if (!routePath.startsWith('/v1/')) {
        const entry = {'/editor':'editor.html','/report-jobs':'report_jobs.html','/requirement-product':'requirement_product_explorer.html'}[routePath];
        const filename = entry || (/^\/static\/[a-zA-Z0-9_.-]+$/.test(routePath) && path.basename(routePath));
        if (!filename || !fs.existsSync(path.join(assets,filename))) return route.fulfill({status:404,body:''});
        return route.fulfill({path:path.join(assets,filename),contentType:mediaTypes[path.extname(filename)]});
      }
      const method = request.method();
      calls.push([method,routePath]);
      if (routePath==='/v1/auth/vercel-preview-login-enabled') return respond({enabled:false});
      if (routePath==='/v1/auth/login' && method==='POST') {
        const {username} = request.postDataJSON();
        user = {username,role:username==='operator'?'db_operator':'data_reader'};
        expired = false;
        return respond({access_token:'fixture-session',user});
      }
      if (!user || expired || request.headers().authorization!=='Bearer fixture-session') return respond({},401);
      if (routePath==='/v1/auth/me') return respond({user});
      if (routePath==='/v1/auth/logout' && method==='POST') {user=null;return respond({ok:true});}
      if (routePath==='/v1/requirement-tasks' || routePath==='/v1/report/jobs') return respond({items:[]});
      if (routePath===sources && method==='GET') return respond({items:rows});
      if (routePath===sources+'/sql' && method==='GET') return respond(source);
      if (routePath===sets && method==='GET') return respond({items:packages});
      if (routePath===profiles && method==='GET') return respond({items:[profile]});
      if (routePath===profiles+'/profile' && method==='GET') return respond({...profile,versions:[version]});
      if (routePath===profiles+'/profile/versions/version/active-mapping' && method==='GET') {
        return user.role==='db_operator'?respond({...version,profile:mapping}):respond({},403);
      }
      if (routePath===sources+'/sql/preview' && method==='POST') {
        if (failPreview) { failPreview=false;return respond({},503); }
        return respond({
          source_id:'sql',profile_version_id:'version',profile_sha256:version.profile_sha256,
          source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64),row_count:1,
          accepted_count:1,rejected_count:0,has_errors:false,
          classifications:[{external_item_id:'FIX-01',classification:'new'}],
          sql_content_preview:{returned_count:1,truncated:false,items:[item]}
        });
      }
      if (routePath===sources+'/sql/first-sql-import' && method==='POST') {
        assert.deepEqual(request.postDataJSON(),{
          profile_version_id:'version',profile_sha256:'a'.repeat(64),source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64)
        });
        assert.equal(packages.some(entry=>entry.source_id==='sql'),false);
        packages.push({source_id:'sql',requirement_set_id:'imported_set',name:'已匯入要項包',active_snapshot_id:'imported',inventory_origin:'unknown'});
        return respond({status:'committed',snapshot_id:'imported',import_run_id:'import_run',accepted_count:1,rejected_count:0});
      }
      if (routePath==='/v1/requirement-snapshots/imported') return respond({snapshot_id:'imported',requirement_set_id:'imported_set'});
      if (routePath==='/v1/requirement-snapshots/imported/items') return respond({items:[{...item,snapshot_id:'imported'}]});
      throw new Error('Unexpected fixture request ' + method + ' ' + routePath);
    });

    const page = await context.newPage();
    const errors = [];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('dialog',dialog=>dialog.accept());
    const element = id => page.locator('#'+id);
    const text = (id, pattern) => page.waitForFunction(([id, pattern]) =>
      new RegExp(pattern).test(document.getElementById(id).textContent), [id, pattern.source]);
    const shot = filename => page.screenshot({path:path.join(output,filename),fullPage:true});

    await page.goto(origin+'/requirement-product');
    await element('reportLoginLink').waitFor();
    assert.equal(await page.locator('input[autocomplete="current-password"]').count(),0);
    assert.equal(calls.length,0);
    await element('reportLoginLink').click();
    await element('editorHttpWarning').waitFor();
    await shot('01-http-login.png');
    await element('authUsername').fill('operator');
    await element('authPassword').fill('browser-fixture-password');
    await element('loginBtn').click();
    await text('authStatus',/確認風險/);
    assert.equal(calls.filter(([,p])=>p==='/v1/auth/login').length,0);
    await element('editorHttpConsent').check();
    await element('loginBtn').click();
    await element('editorReturnLink').click();

    await text('sourceBrowserStatus',/顯示 2 \/ 3/);
    await text('reportAuthUser',/db_operator/);
    await element('reportLoginLink').waitFor({state:'hidden'});
    await element('sourceBrowserAll').check();
    await element('sourceBrowserInventory').locator('summary').click();
    await text('sourceBrowserInventoryRows',/歷史 E2E 名稱.*未知/);
    await shot('02-source-inventory.png');
    await element('sourceBrowserOrigin').selectOption('package:test');
    await text('sourceBrowserStatus',/顯示 1 \/ 3/);
    await element('workspaceSetup').click();
    await text('sqlWizardProfileStatus',/可直接選取/);
    await element('sqlWizardName').fill(source.name);
    await element('sqlWizardInspect').click();
    await text('sqlWizardNext',/讀取並預覽 SQL/);
    await element('sqlWizardNext').click();
    await text('sqlWizardStatus',/操作未能確認完成/);
    assert.equal(await element('sqlWizardNext').isDisabled(),true);
    assert.equal(calls.filter(([,p])=>p.endsWith('/preview')).length,1);
    await element('sqlWizardInspect').click();
    await text('sqlWizardNext',/讀取並預覽 SQL/);
    await element('sqlWizardNext').click();
    await text('sqlWizardRows',/此為 Chromium 測試資料/);
    await text('sqlWizardNext',/確認並匯入/);
    await shot('03-reviewed-sql-preview.png');
    await element('sqlWizardNext').click();
    await text('sqlWizardStatus',/首次匯入完成/);
    await shot('04-import-complete.png');
    await element('sqlWizardOpenSchedules').click();
    await element('workspaceSchedulesPanel').waitFor();
    await element('workspaceSetup').click();
    await element('sqlWizardOpenPackage').click();
    await page.waitForFunction(()=>document.getElementById('sourceBrowserSelect').value==='sql');
    await element('sourceBrowserRead').click();
    await text('sourceBrowserRows',/此為 Chromium 測試資料/);
    assert.deepEqual(calls.filter(([method,path])=>method==='POST' && path.startsWith('/v1/requirement')),
      [['POST',sources+'/sql/preview'],['POST',sources+'/sql/preview'],['POST',sources+'/sql/first-sql-import']]);
    expired = true;
    await element('sourceBrowserLoad').click();
    await text('reportAuthStatus',/登入已失效/);
    assert.equal(await element('authToken').inputValue(),'');
    assert.equal(await page.evaluate(()=>localStorage.getItem('sra_editor_token')),null);

    await page.goto(origin+'/report-jobs#job=fixture_1');
    await element('reportLoginLink').click();
    await element('authUsername').fill('reader');
    await element('authPassword').fill('browser-fixture-password');
    await element('editorHttpConsent').check();
    await element('loginBtn').click();
    await element('editorReturnLink').click();
    await text('reportAuthUser',/data_reader/);
    assert.equal(new URL(page.url()).hash,'#job=fixture_1');
    await page.locator('.global-tree-nav a[href="/requirement-product"]').click();
    await text('reportAuthUser',/data_reader/);
    await element('workspaceSetup').click();
    await element('sqlWizardName').fill(source.name);
    await element('sqlWizardInspect').click();
    await text('sqlWizardStatus',/權限不足/);
    assert.equal(await element('sqlWizardNext').isDisabled(),true);
    await element('reportLogoutBtn').click();
    await text('reportAuthStatus',/已登出 SRAF/);
    assert.deepEqual(errors,[]);
    console.log('Chromium operator fixture: PASS (login, expiry, RBAC, inventory, reviewed import)');
  } finally { await browser.close(); }
}

main().catch(error=>{ console.error(error);process.exitCode=1; });
