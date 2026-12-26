'use strict';

// Offline Chromium scenario. The browser uses repository assets and an in-memory
// API fixture. It never reaches an external server or a configured deployment.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const root = path.join(__dirname, '..');
const assets = path.join(root, 'sra_api', 'static');
const output = process.argv[2];
const origin = 'http://sraf.fixture.test';
const httpsOrigin = 'https://sraf.fixture.test';
const profiles = '/v1/requirement-import-profiles';
const sources = '/v1/requirement-sources';
const sets = '/v1/requirement-sets';
const schedules = '/v1/requirement-schedules';
const schedulePath = schedules + '/nightly';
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
const item = {external_item_id:'FIX-01',title:'操作驗證條目',prompt_content:'此為 Chromium 測試資料。',expires_at:'2028-01-31T01:30:00Z',source_updated_at:'2026-12-16T08:30:00Z'};
const item2 = {...item,external_item_id:'FIX-02',title:'另一筆要項',prompt_content:'<b>保留的 SQL 原文</b>\n下一行',expires_at:null};
const instruction = '請使用慧雲資料庫\n<em>以原文顯示</em> 🧪';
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
  const wordBytes = execFileSync(process.env.PYTHON || 'python', ['-c',
    'import sys; from docx import Document; d = Document(); d.add_paragraph("Chromium Word fixture"); d.save(sys.stdout.buffer)']);
  try {
    const context = await browser.newContext({viewport:{width:1280,height:960}});
    const calls = [];
    let user, schedule, expired = false, failPreview = true, lostCreate = true, refreshReady = true;
    let supersedeDraft = false;
    let trustedLan = false, scheduleMode = '', allowWord = false;
    const importedPackage = () => packages.find(row => row.source_id === 'sql');
    const digest = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
    const configFields = body => ({
      timezone:body.timezone, recurrence:body.recurrence, run_policy:body.run_policy, model:body.model
    });
    function addVersion(body) {
      const common = body.common_instruction?.trim() || null;
      const config = configFields(body);
      const value = {
        ...config, common_instruction:common, config_schema_version:common ? 2 : 1,
        activation_blocked_reason:common ? 'schedule_common_instruction_worker_unverified' : null,
        schedule_id:schedule.schedule_id, schedule_version_id:'version-' + (schedule.versions.length + 1),
        version_number:schedule.versions.length + 1, status:'draft', config_sha256:digest([config,common])
      };
      schedule.versions.push(value);
      return value;
    }
    function enableReview() {
      const active = schedule.versions.find(value => value.schedule_version_id === schedule.active_version_id);
      const review = {
        ...configFields(active), schedule_id:schedule.schedule_id, name:schedule.name,
        requirement_set_id:schedule.requirement_set_id, enabled:schedule.enabled,
        schedule_version_id:active.schedule_version_id, version_number:active.version_number,
        config_sha256:active.config_sha256, source_id:source.source_id, snapshot_id:importedPackage().active_snapshot_id,
        source_config:source.source_config, profile_id:profile.profile_id,
        profile_version_id:version.profile_version_id, profile_sha256:version.profile_sha256,
        deadline_policy:'finite_source_deadline_required',selection_at:'2027-01-31T01:30:00Z',
        selection_counts:{eligible_count:1,missing_deadline_count:1,expired_count:0,selected_count:1}
      };
      return {...review,review_sha256:digest(review),api_refresh_configured:true,local_worker_refresh_observed:true};
    }
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (![origin,httpsOrigin].includes(url.origin)) return route.abort();
      const routePath = url.pathname;
      const respond = (json,status=200) => route.fulfill({status,json});
      const reject = (code,status=409) => respond({detail:{code}},status);
      if (!routePath.startsWith('/v1/')) {
        const entry = {'/editor':'editor.html','/report-jobs':'report_jobs.html','/requirement-product':'requirement_product_explorer.html'}[routePath];
        const filename = entry || (/^\/static\/[a-zA-Z0-9_.-]+$/.test(routePath) && path.basename(routePath));
        if (!filename || !fs.existsSync(path.join(assets,filename))) return route.fulfill({status:404,body:''});
        if (trustedLan && filename === 'sraf_web_session.js') {
          const body = fs.readFileSync(path.join(assets,filename),'utf8')
            .replace('/* deployment policy */ false','/* deployment policy */ true');
          return route.fulfill({body,contentType:mediaTypes['.js']});
        }
        return route.fulfill({path:path.join(assets,filename),contentType:mediaTypes[path.extname(filename)]});
      }
      const method = request.method();
      calls.push([method,routePath]);
      if (routePath==='/v1/auth/vercel-preview-login-enabled') return respond({enabled:false});
      if (routePath==='/v1/auth/login' && method==='POST') {
        const {username} = request.postDataJSON();
        user = {username,role:{operator:'db_operator',admin:'superuser'}[username] || 'data_reader'};
        expired = false;
        return respond({access_token:'fixture-session',user});
      }
      if (!user || expired || request.headers().authorization!=='Bearer fixture-session') return respond({},401);
      if (routePath==='/v1/auth/me') return respond({user});
      if (routePath==='/v1/auth/logout' && method==='POST') {user=null;return respond({ok:true});}
      if (routePath==='/v1/report/jobs') return respond({items:[]});
      if (scheduleMode && routePath==='/v1/requirement-tasks') return reject(
        scheduleMode==='disabled' ? 'requirement_product_disabled' : 'requirement_dependency_unavailable',503);
      if (scheduleMode && routePath===schedules) return reject('requirement_scheduler_'+scheduleMode,503);
      if (scheduleMode==='disabled' && routePath===sources) return reject('requirement_pipeline_disabled',503);
      if (routePath==='/v1/requirement-tasks') return respond({items:[]});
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
          source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64),row_count:2,
          accepted_count:2,rejected_count:0,has_errors:false,
          classifications:[item,item2].map(row=>({external_item_id:row.external_item_id,classification:'new'})),
          sql_content_preview:{returned_count:2,truncated:false,items:[item,item2]}
        });
      }
      if (routePath===sources+'/sql/first-sql-import' && method==='POST') {
        assert.deepEqual(request.postDataJSON(),{
          profile_version_id:'version',profile_sha256:'a'.repeat(64),source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64)
        });
        assert.equal(packages.some(entry=>entry.source_id==='sql'),false);
        packages.push({source_id:'sql',requirement_set_id:'imported_set',name:'已匯入要項包',active_snapshot_id:'imported',inventory_origin:'unknown'});
        return respond({status:'committed',snapshot_id:'imported',import_run_id:'import_run',accepted_count:2,rejected_count:0});
      }
      for (const snapshot_id of ['imported','refreshed']) {
        const prefix = '/v1/requirement-snapshots/' + snapshot_id;
        if (routePath===prefix) return respond({snapshot_id,requirement_set_id:'imported_set',import_run_id:'import_run'});
        if (routePath===prefix+'/items') return respond({items:[
          {...item,snapshot_id,requirement_id:'item1',requirement_version_id:'item1-v1'},
          {...item2,snapshot_id,requirement_id:'item2',requirement_version_id:'item2-v1'}
        ]});
      }
      if (routePath===schedules+'/sql-refresh-status' && method==='GET') return respond({
        local_sql_refresh_ready:refreshReady,reason:refreshReady ? null : 'schedule_refresh_worker_unverified'
      });
      if (routePath===schedules && method==='GET') {
        if (url.searchParams.has('overview')) {
          const search = url.searchParams.get('search');
          const offset = Number(url.searchParams.get('offset'));
          const list = schedule ? [{...schedule,source_id:'sql',package_name:'已匯入要項包',
            source_type:'sql_query',timezone:'Asia/Taipei',latest_status:'draft',in_progress:allowWord ? 0 : 1,
            recurrence:schedule.versions.at(-1)?.recurrence,last_state:'completed'}] : [];
          if (search==='同名') for (let i=0;i<21;i++)
            list.push({schedule_id:'same'+i,requirement_set_id:'set'+i,name:'同名',enabled:false});
          const matches = list.filter(row=>(!search || row.name.includes(search)) &&
            (!url.searchParams.has('enabled') || String(row.enabled)===url.searchParams.get('enabled')));
          return respond({items:matches.slice(offset,offset+20),limit:20,offset});
        }
        assert.equal(url.searchParams.get('requirement_set_id'),'imported_set');
        return respond({items:schedule ? [schedule] : [],limit:Number(url.searchParams.get('limit')),
          offset:Number(url.searchParams.get('offset'))});
      }
      if (routePath===schedules+'/drafts' && method==='POST') {
        if (user.role==='data_reader') return reject('require_db_operator',403);
        const body = request.postDataJSON();
        assert.deepEqual(body,{name:'每週情報排程',source_id:'sql',requirement_set_id:'imported_set',snapshot_id:'imported'});
        assert.equal(schedule,undefined,'a lost response must not cause duplicate drafts');
        schedule = {schedule_id:'nightly',name:body.name,requirement_set_id:body.requirement_set_id,
          enabled:false,active_version_id:null,next_run_at:null,versions:[]};
        if (lostCreate) { lostCreate=false;return respond({},503); }
        return respond(schedule,201);
      }
      if (routePath===schedulePath && method==='GET') return respond(schedule);
      if (routePath===schedulePath+'/versions/drafts' && method==='POST') {
        if (user.role==='data_reader') return reject('require_db_operator',403);
        const body = request.postDataJSON();
        assert.equal(body.requirement_set_id,schedule.requirement_set_id);
        assert.equal(body.expected_active_version_id,schedule.active_version_id);
        assert.equal(body.latest_version_number,schedule.versions.length);
        assert.equal(body.sql_snapshot.source_id,'sql');
        if (body.sql_snapshot.snapshot_id!==importedPackage().active_snapshot_id) return reject('schedule_draft_set_changed');
        return respond(addVersion(body),201);
      }
      const versionMatch = /^\/v1\/requirement-schedules\/nightly\/versions\/(version-\d+)(\/approve-reviewed)?$/.exec(routePath);
      if (versionMatch) {
        const value = schedule.versions.find(row => row.schedule_version_id===versionMatch[1]);
        if (!versionMatch[2] && method==='GET') return respond(value);
        if (user.role!=='superuser') return reject('require_superuser',403);
        if (value.config_schema_version===2) return reject('schedule_common_instruction_worker_unverified');
        const body = request.postDataJSON();
        assert.deepEqual(body.sql_snapshot,{source_id:'sql',snapshot_id:importedPackage().active_snapshot_id});
        assert.equal(body.config_sha256,value.config_sha256);
        if (supersedeDraft) { supersedeDraft=false;addVersion(value); }
        if (value !== schedule.versions.at(-1) || body.expected_active_version_id !== schedule.active_version_id) {
          return reject('schedule_approval_changed');
        }
        value.status = 'approved';
        schedule.active_version_id = value.schedule_version_id;
        return respond({...value,enabled:false,next_run_at:null});
      }
      const selectionRoute = routePath.match(/^\/v1\/requirement-schedules\/nightly\/versions\/(version-\d+)\/selection-preview$/);
      if (selectionRoute && method==='GET') {
        assert.equal(url.searchParams.get('source_id'),'sql');
        const snapshot_id = url.searchParams.get('snapshot_id');
        assert.equal(snapshot_id,importedPackage().active_snapshot_id);
        const selected = schedule.versions.find(value=>value.schedule_version_id===selectionRoute[1]);
        return respond({schedule_id:schedule.schedule_id,schedule_version_id:selected.schedule_version_id,
          config_sha256:selected.config_sha256,source_id:'sql',snapshot_id,
          deadline_policy:'finite_source_deadline_required',selection_at:'2027-01-31T01:30:00Z',
          selection_counts:{eligible_count:1,missing_deadline_count:1,expired_count:0,selected_count:1}
        });
      }
      if (routePath===schedulePath+'/enable-review' || routePath===schedulePath+'/enable-reviewed') {
        if (user.role!=='superuser') return reject('require_superuser',403);
        if (!refreshReady) return reject('schedule_refresh_worker_unverified');
        const review = enableReview();
        if (method==='GET') return respond(review);
        if (request.postDataJSON().review_sha256 !== review.review_sha256) return reject('schedule_enable_changed');
        schedule.enabled = true;
        schedule.next_run_at = '2027-01-31T01:30:00Z';
        return respond({...review,enabled:true,next_run_at:schedule.next_run_at});
      }
      const batch = {schedule_id:'nightly',batch_run_id:'b',schedule_version_id:'version-3',
        created_at:'2027-01-31T18:30:00Z',scheduled_for:'2027-01-31T18:30:00Z',
        completed_at:'2027-01-31T18:41:00Z',trigger_type:'scheduled',state:'completed',
        selected_count:allowWord?4:1,success_count:allowWord?4:1,skipped_count:2,failure_count:0};
      if (routePath===schedulePath+'/runs') return respond({items:[batch],limit:20,offset:0});
      if (routePath===schedulePath+'/runs/b/summary') return respond(batch);
      if (routePath===schedulePath+'/runs/b/items') return respond({...batch,limit:20,offset:0,
        items:['all_active','expired_at_selection','missing_deadline',...(allowWord ? ['all_active','all_active','all_active'] : [])].map((reason,i)=>({
          run_item_id:'i'+i,requirement_id:'r'+i,requirement_version_id:'v'+i,title:'測試要項'+i,external_item_id:'FIX-'+i,
          execution_state:reason==='all_active'?'completed':'not_selected',selection_reason:reason,
          selection_status:reason==='all_active'?'selected':'skipped',artifact_evidence_recorded:reason==='all_active',
          word_status:['word_available','word_not_produced','word_not_produced','word_artifact_missing','word_forbidden','word_artifact_invalid'][i],
          operator_triage:reason==='all_active'?'artifact_recorded':'deadline_review'}))});
      if (routePath===schedulePath+'/runs/b/items/i0/word') return allowWord && user.role==='data_reader'
        ? route.fulfill({body:wordBytes,contentType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'})
        : reject('word_forbidden',403);
      if (routePath===schedulePath+'/disable-reviewed' && method==='POST') {
        schedule.enabled=false; schedule.next_run_at=null; return respond(schedule);
      }
      throw new Error('Unexpected fixture request ' + method + ' ' + routePath);
    });

    const page = await context.newPage();
    const errors = [];
    page.on('pageerror',error=>{console.error(error);errors.push(error.message);});
    page.setDefaultTimeout(6000);
    page.on('dialog',dialog=>dialog.accept());
    const element = id => page.locator('#'+id);
    const text = (id, pattern) => page.waitForFunction(([id, pattern]) =>
      new RegExp(pattern).test(document.getElementById(id).textContent), [id, pattern.source]);
    const shot = filename => page.screenshot({path:path.join(output,filename),fullPage:true});
    const writeCount = () => calls.filter(([method,url]) => method==='POST' && url.startsWith(schedules)).length;
    const commit = async label => {
      await text('swCommit',label);
      assert.equal(await element('swCommit').isDisabled(),true,'confirmation must be explicit and fresh');
      await element('swConfirm').check();
      await element('swCommit').click();
    };
    const login = async username => {
      await element('reportLoginLink').click();
      await element('authUsername').fill(username);
      await element('authPassword').fill('browser-fixture-password');
      await element('editorHttpConsent').check();
      await element('loginBtn').click();
      await element('editorReturnLink').click();
      await text('reportAuthUser',new RegExp(username));
    };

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
    assert.equal(await element('sqlWizardNext').isDisabled(),true);
    assert.equal(await element('sqlWizardStep3').getAttribute('aria-current'),'step');
    assert.equal(await element('sqlSetupAdvanced').getAttribute('open'),null);
    await element('sqlWizardConfirm').check();
    await element('sqlWizardNext').evaluate(button=>{button.click();button.click();});
    await text('sqlWizardStatus',/首次匯入完成.*2 筆/);
    assert.equal(calls.filter(([,p])=>p.endsWith('/first-sql-import')).length,1);
    assert.equal(await element('sqlWizardStep4').getAttribute('aria-current'),'step');
    assert.equal(await element('sqlWizardMapping').getAttribute('open'),null);
    await shot('04-import-complete.png');
    await element('sqlWizardOpenSchedules').click();
    await element('workspaceSchedulesPanel').waitFor();
    await text('swPackageDetails',/已匯入要項包.*快照要項數2/);
    await text('swIdentityDetails',/有效快照.*imported/);
    assert.equal(await element('swTechnical').getAttribute('open'),null);
    assert.equal(await element('swSource').inputValue(),'sql');
    await element('swContent').locator('summary').click();
    await text('swItems',/保留的 SQL 原文/);
    await shot('05-schedule-package-review.png');
    await element('swName').fill('每週情報排程');
    await commit(/建立排程草稿/);
    await text('swStatus',/不自動重送/);
    assert.equal(writeCount(),1);
    assert.equal(await element('swCommit').isDisabled(),true);
    await element('swRead').click();
    await text('swStatus',/已核對停用排程/);
    await text('swScheduleDetails',/每週情報排程.*未啟用.*尚未核准/);
    assert.equal(await element('swSchedule').inputValue(),'nightly');
    assert.equal(writeCount(),1);
    assert.equal(await element('swModel').inputValue(),'SRA-Structured Retrieval Agent');
    await element('swKind').selectOption('weekly');
    await element('swWeekly').locator('input[value="1"]').check();
    await element('swWeekly').locator('input[value="5"]').check();
    await element('swPolicy').selectOption('changed_only');
    await element('swInstruction').fill('🧪'.repeat(2001));
    await text('swInstructionLength',/2001 \/ 2000/);
    assert.equal(await element('swConfirm').isDisabled(),true);
    await element('swInstruction').fill('🧪'.repeat(2000));
    await text('swInstructionLength',/2000 \/ 2000/);
    assert.equal(await element('swConfirm').isEnabled(),true);
    await element('swInstruction').fill(instruction);
    await element('swContent').locator('summary').click();
    await text('swItems',/以原文顯示/);
    assert.equal(await element('swItems').locator('em, b').count(),0);
    assert.equal(await element('swItems').locator('tr').first().locator('td').last().textContent(),instruction+'\n\n'+item.prompt_content);
    importedPackage().active_snapshot_id = 'refreshed';
    await commit(/保存版本草稿/);
    await text('swStatus',/快照已變更.*不自動重送/);
    assert.equal(schedule.versions.length,0);
    assert.equal(writeCount(),2);
    await element('swRead').click();
    await text('swIdentityDetails',/refreshed/);
    await commit(/保存版本草稿/);
    await text('swStatus',/已回讀含共同前置指令/);
    await text('swVersionIdentity',/schedule_common_instruction_worker_unverified/);
    assert.deepEqual(schedule.versions[0].recurrence,{kind:'weekly',local_time:'08:00:00',weekdays:[1,5]});
    assert.equal(schedule.versions[0].common_instruction,instruction);
    assert.equal(schedule.versions[0].run_policy,'changed_only');
    assert.equal(await element('swAction').isHidden(),true);
    assert.equal(await element('swVersionDetails').locator('em').count(),0);
    await element('swContent').locator('summary').click();
    await shot('06-common-instruction-blocked.png');
    await element('workspaceSetup').click();
    await element('sqlWizardOpenPackage').click();
    await page.waitForFunction(()=>document.getElementById('sourceBrowserSelect').value==='sql');
    await text('sourceBrowserRows',/此為 Chromium 測試資料/);
    await text('sourceBrowserRows',/2026-12-16 16:30:00 \(UTC\+08:00\)/);
    await text('sourceBrowserRows',/未設定/);
    const content = element('sourceBrowserRows').locator('details').nth(1);
    assert.equal(await content.getAttribute('open'),null);
    await content.locator('summary').click();
    assert.equal(await content.locator('.requirement-content-text').textContent(),item2.prompt_content);
    assert.equal(await content.locator('b').count(),0);
    assert.equal(await element('sourceBrowserTechnical').getAttribute('open'),null);
    await shot('10-saved-items-and-deadlines.png');
    assert.deepEqual(calls.filter(([method,path])=>method==='POST' && path.startsWith(sources)),
      [['POST',sources+'/sql/preview'],['POST',sources+'/sql/preview'],['POST',sources+'/sql/first-sql-import']]);
    expired = true;
    await element('sourceBrowserLoad').click();
    await text('reportAuthStatus',/登入已失效/);
    assert.equal(await element('authToken').inputValue(),'');
    assert.equal(await page.evaluate(()=>localStorage.getItem('sra_editor_token')),null);

    await page.goto(origin+'/report-jobs#job=fixture_1');
    await login('reader');
    await text('reportAuthUser',/data_reader/);
    assert.equal(new URL(page.url()).hash,'#job=fixture_1');
    await page.locator('.global-tree-nav a[href="/requirement-product"]').click();
    await text('reportAuthUser',/data_reader/);
    await element('workspaceSetup').click();
    await element('sqlWizardName').fill(source.name);
    await element('sqlWizardInspect').click();
    await text('sqlWizardStatus',/權限不足/);
    assert.equal(await element('sqlWizardNext').isDisabled(),true);
    await element('workspaceSources').click();
    await element('sourceBrowserSelect').selectOption('sql');
    await element('sourceBrowserScheduleWizard').click();
    await text('swBlocked',/僅能保存草稿/);
    assert.equal(await element('swAction').isHidden(),true);
    assert.equal(await element('swNewVersion').isHidden(),true);
    await element('reportLogoutBtn').click();
    await text('reportAuthStatus',/已登出 SRAF/);

    await login('admin');
    await page.waitForFunction(() => Array.from(document.getElementById('sourceBrowserSelect').options).some(option => option.value==='sql'));
    await element('sourceBrowserSelect').selectOption('sql');
    await element('sourceBrowserScheduleWizard').click();
    await text('swStatus',/已回讀含共同前置指令/);
    assert.equal(await element('swAction').isHidden(),true);
    assert.equal(writeCount(),3);
    await element('swNewVersion').click();
    assert.equal(await element('swInstruction').inputValue(),instruction);
    await element('swKind').selectOption('monthly');
    await element('swMonthDay').fill('31');
    await element('swTime').fill('09:30');
    await element('swPolicy').selectOption('new_or_changed');
    await element('swInstruction').fill('  \n  ');
    await commit(/保存版本草稿/);
    await text('swStatus',/已回讀草稿/);
    const plain = schedule.versions[1];
    assert.equal(plain.config_schema_version,1);
    assert.equal(plain.common_instruction,null);
    assert.deepEqual(plain.recurrence,{kind:'monthly',local_time:'09:30:00',day:31,invalid_day:'last_day'});
    assert.equal(plain.run_policy,'new_or_changed');
    assert.equal(await element('swComposedHeading').isHidden(),true);
    supersedeDraft = true;
    await commit(/核准所審閱版本/);
    await text('swStatus',/版本已變更.*不自動重送/);
    assert.equal(schedule.active_version_id,null);
    assert.equal(writeCount(),5);
    await element('swRead').click();
    await text('swVersionDetails',/第 3 版/);
    await commit(/核准所審閱版本/);
    await text('swStatus',/讀取伺服器啟用審閱/);
    assert.equal(schedule.enabled,false);
    assert.equal(schedule.active_version_id,'version-3');
    await text('swDeadlineCounts',/符合期限 1.*未設定 1.*策略選取 1/);
    await shot('07-schedule-enable-review.png');
    refreshReady = false;
    await commit(/啟用自動排程/);
    await text('swStatus',/無法核對本機.*不自動重送/);
    assert.equal(schedule.enabled,false);
    assert.equal(writeCount(),7);
    await element('swRead').click();
    await text('swStatus',/保持停用.*無法核對本機/);
    assert.equal(await element('swAction').isHidden(),true);
    refreshReady = true;
    await element('swRead').click();
    await text('swStatus',/讀取伺服器啟用審閱/);
    await commit(/啟用自動排程/);
    await text('swStatus',/已啟用.*下次執行時間/);
    await text('swScheduleDetails',/2027-01-31 09:30/);
    assert.equal(schedule.enabled,true);
    assert.equal(writeCount(),8);
    assert.equal(schedule.versions[0].common_instruction,instruction);
    await shot('08-schedule-enabled.png');
    // Opening an already enabled schedule with a separate draft shows both versions.
    const newerDraft = addVersion({...plain,common_instruction:instruction});
    await element('swRead').click();
    await text('swVersionIdentity',new RegExp(newerDraft.schedule_version_id));
    await text('swScheduleDetails',/已啟用.*目前使用版本.*第 3 版/);
    await element('swActive').locator(':scope > summary').click();
    await text('swActiveDetails',/第 3 版.*設定 schema1/);
    assert.equal(await element('swAction').isHidden(),true);
    assert.equal(writeCount(),8);
    await shot('09-active-version-and-blocked-draft.png');
    await element('workspaceRuns').click();
    await element('scheduleRows').getByText('查看執行紀錄').click();
    await text('scheduleRunRows',/2027-02-01 02:30/);
    await text('scheduleItemRows',/測試要項0.*下載 Word.*選取時已到期.*未設定期限/);
    await element('scheduleItemRows').getByText('下載 Word').click();
    await text('scheduleWordMessage',/沒有下載權限/);
    await shot('09-history.png');
    await element('workspaceSchedules').click();
    await text('scheduleRows',/仍有批次進行中/);
    await shot('11-manager.png');
    await element('scheduleSearch').fill('同名');
    await element('scheduleLoad').click();
    await text('scheduleRows',/來源未知/);
    assert.equal(await element('scheduleRows').locator('tr').count(),20);
    await element('scheduleNext').click();
    await text('schedulePage',/第 2 頁/);
    assert.equal(await element('scheduleRows').locator('tr').count(),1);
    await element('scheduleFilterEnabled').selectOption('true');
    await element('scheduleLoad').click();
    await text('scheduleMessage',/沒有已啟用排程/);
    await element('workspaceSchedules').click();
    await element('scheduleRows').getByRole('button',{name:'停用',exact:true}).click();
    await text('scheduleMaintainMessage',/停用不會取消/);
    await shot('12-stop.png');
    await element('scheduleMaintainConfirm').check();
    await element('scheduleMaintainDisable').click();
    await text('scheduleMessage',/已停用未來/);
    await element('scheduleRows').getByText('編輯').click();
    await element('swConfig').waitFor();
    assert.equal(await element('swTimezone').inputValue(),newerDraft.timezone);
    await shot('13-edit.png');
    await element('backSchedules').click();
    await element('newSchedule').click();
    await element('swName').waitFor();
    assert.equal(await element('swSchedule').inputValue(),'');
    assert.equal(await element('swInstruction').inputValue(),'');
    assert.equal(writeCount(),9);

    // The same editor route and cross-page token work on an explicitly selected LAN.
    trustedLan = true;
    await page.evaluate(() => window.localStorage.clear());
    await page.goto(origin+'/editor#requirement-product');
    await element('authUsername').waitFor();
    assert.equal(await element('editorHttpWarning').isHidden(),true);
    await shot('14-trusted-lan-login.png');
    await element('authUsername').fill('reader');
    await element('authPassword').fill('browser-fixture-password');
    await element('loginBtn').click();
    await element('editorReturnLink').click();
    await text('reportAuthUser',/reader.*data_reader/);
    allowWord = true;
    await element('workspaceRuns').click();
    await text('scheduleRows',/未啟用/);
    await element('scheduleRows').getByText('查看執行紀錄').click();
    await text('scheduleItemRows',/下載 Word.*未產出.*找不到 Word 檔案.*無下載權限.*Word 檔案異常/);
    assert.equal(await element('batchTechnical').getAttribute('open'),null);
    assert.equal(await element('maintenance').isHidden(),true);
    await shot('15-reader-history.png');
    const downloaded = page.waitForEvent('download');
    await element('scheduleItemRows').getByText('下載 Word').click();
    assert.deepEqual(fs.readFileSync(await (await downloaded).path()),wordBytes);
    await text('scheduleWordMessage',/已開始下載/);

    scheduleMode = 'disabled';
    await element('workspaceSchedules').click();
    await text('scheduleMessage',/報告排程尚未設定/);
    assert.equal(await element('newSchedule').isHidden(),true);
    await shot('16-core-only-schedule.png');
    await element('workspaceSources').click();
    await element('sourceBrowserLoad').click();
    await text('sourceBrowserStatus',/要項 SQL 尚未設定/);
    await shot('17-core-only-sources.png');
    scheduleMode = 'unavailable';
    await element('workspaceSchedules').click();
    await text('scheduleMessage',/報告排程目前無法使用/);
    await shot('18-worker-unavailable.png');
    await page.goto(origin+'/report-jobs');
    await text('reportAuthUser',/reader.*data_reader/);

    // HTTPS does not require an HTTP consent even with the LAN switch off.
    trustedLan = false;
    await page.goto(httpsOrigin+'/editor#requirement-product');
    await element('authUsername').waitFor();
    assert.equal(await element('editorHttpWarning').isHidden(),true);
    await shot('19-https-login.png');
    await element('authUsername').fill('reader');
    await element('authPassword').fill('browser-fixture-password');
    await element('loginBtn').click();
    await element('editorReturnLink').click();
    await text('reportAuthUser',/reader.*data_reader/);
    assert.equal(writeCount(),9);
    assert.deepEqual(errors,[]);
    console.log('Chromium operator fixture: PASS (login, inventory, SQL import, schedule role handoff, drift and enablement)');
  } finally { await browser.close(); }
}

main().catch(error=>{ console.error(error);process.exitCode=1; });
