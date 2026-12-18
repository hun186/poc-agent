'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.join(__dirname,'..');
const template=JSON.parse(fs.readFileSync(path.join(root,'config/requirements/import_profile.requirement_demo.sql_rows.v1.example.json')));
const canonical={...template,worksheet:null,mapping:Object.fromEntries(Object.entries(template.mapping).map(([k,f])=>[k,{aliases:[],required:false,type:'text',match:'normalized',transforms:[],default:null,...f}]))};
const digest='a'.repeat(64),profilePath='/v1/requirement-import-profiles',sourcePath='/v1/requirement-sources',setPath='/v1/requirement-sets';
function node(){return {value:'',textContent:'',hidden:false,disabled:false,children:[],handlers:{},dataset:{},setAttribute(){},replaceChildren(...children){this.children=children;},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],events={},navigation=[];
let sourceConflict=false;
let profile={profile_id:'p',name:'Existing Demo Profile',enabled:false,active_version_id:null,versions:[]},source=null,set=null,consent=true,lost=false,ambiguous=false,badMapping=false,truncated=false,operator=false;
const version={profile_id:'p',profile_version_id:'v',profile_sha256:digest,version_number:1,status:'draft',format:'sql_rows',source_mode:'authoritative_snapshot'};
const config={connection_ref:'requirement_upstream',query_ref:'requirement_upstream_all'};
const preview={source_id:'s',profile_version_id:'v',profile_sha256:digest,source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64),row_count:1,accepted_count:1,rejected_count:0,has_errors:false,classifications:[{external_item_id:'1',classification:'new'}],sql_content_preview:{returned_count:1,truncated:false,items:[{external_item_id:'1',title:'<title>',prompt_content:'<body>'}]}};
function clone(x){return JSON.parse(JSON.stringify(x));}
async function fetch(url,options){
  const method=options.method,body=options.body?JSON.parse(options.body):null;calls.push({url,method,body});
  assert.equal(options.credentials,'omit');assert.equal(options.cache,'no-store');assert.equal(options.redirect,'error');
  if(operator && (url.endsWith('/review')||url.endsWith('/enable-review')||url.endsWith('/enable-reviewed')||url.endsWith('/approve-reviewed')))return {ok:false,status:403};
  let r;
  if(url===profilePath&&method==='GET')r={items:ambiguous?[profile,{...profile,profile_id:'other'}]:[profile]};
  else if(url===profilePath+'/p'&&method==='GET')r=profile;
  else if(url===profilePath+'/p/versions'&&method==='POST'){assert.deepEqual(body.profile,template);profile.versions=[{...version}];r=profile.versions[0];}
  else if(url===profilePath+'/p/versions/v/review'&&method==='GET')r={...profile.versions[0],profile:badMapping?{...canonical,source_timezone:'UTC'}:canonical};
  else if(url===profilePath+'/p/versions/v/active-mapping'&&method==='GET'){assert.equal(profile.enabled,true);assert.equal(profile.active_version_id,'v');r={...profile.versions[0],profile:canonical};}
  else if(url===profilePath+'/p/versions/v/approve-reviewed'&&method==='POST'){assert.deepEqual(body,{profile_sha256:digest});profile.versions[0].status='approved';profile.active_version_id='v';r={...profile.versions[0],active_version_id:'v',enabled:false};}
  else if(url===profilePath+'/p/versions/v/enable-reviewed'&&method==='POST'){profile.enabled=true;r={...profile.versions[0],active_version_id:'v',enabled:true};}
  else if(url===sourcePath&&method==='GET')r={items:sourceConflict?
    [{source_id:'c1',name:'Demo Package'},{source_id:'c2',name:'Demo Package'}]:source?[source]:[]};
  else if(url===sourcePath&&method==='POST'){assert.deepEqual(body.source_config,config);source={...body,source_id:'s'};r=source;if(lost){lost=false;throw Error('lost response');}}
  else if(url===sourcePath+'/s'&&method==='GET')r=source;
  else if(url===setPath&&method==='GET')r={items:set?[set]:[]};
  else if(url==='/v1/requirement-snapshots/snap')r={snapshot_id:'snap',requirement_set_id:'set',import_run_id:'run'};
  else if(url==='/v1/requirement-snapshots/snap/items')r={items:[{...preview.sql_content_preview.items[0],snapshot_id:'snap'}]};
  else if(url===sourcePath+'/s/enable-review'&&method==='GET')r={...source,profile_version_id:'v',profile_sha256:digest,review_sha256:digest,profile:canonical};
  else if(url===sourcePath+'/s/enable-reviewed'&&method==='POST'){assert.deepEqual(body,{review_sha256:digest});source.enabled=true;r={...source,profile_version_id:'v',review_sha256:digest};}
  else if(url===sourcePath+'/s/preview'&&method==='POST')r=truncated?{...preview,sql_content_preview:{...preview.sql_content_preview,truncated:true}}:preview;
  else if(url===sourcePath+'/s/first-sql-import'&&method==='POST'){assert.deepEqual(body,{profile_version_id:'v',profile_sha256:digest,source_sha256:'b'.repeat(64),source_config_sha256:'c'.repeat(64)});set={source_id:'s',requirement_set_id:'set',active_snapshot_id:'snap'};r={status:'committed',snapshot_id:'snap',import_run_id:'run',accepted_count:1,rejected_count:0};}
  else throw Error('unexpected request '+method+' '+url);
  return {ok:true,json:async()=>clone(r)};
}
vm.runInNewContext(fs.readFileSync(path.join(root,'sra_api/static/requirement_sql_wizard.js'),'utf8'),{document:{getElementById:$,createElement:node},window:{confirm:()=>consent,addEventListener:(k,f)=>events[k]=f,dispatchEvent:event=>navigation.push(event.detail)},fetch,encodeURIComponent,CustomEvent});
const fire=(id,e='click')=>$(id).handlers[e]();
const next=()=>{if(consent) $('sqlWizardConfirm').checked=true;return fire('sqlWizardNext');};
const inspect=()=>fire('sqlWizardInspect');
(async()=>{
  assert.equal(calls.length,0);
  $('authToken').value='test';fire('authToken','input');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal($('sqlWizardProfile').children[1].value,'p');
  assert.match($('sqlWizardProfile').children[1].textContent,/停用/);
  $('sqlWizardName').value='Demo Package';
  sourceConflict=true;await inspect();assert.match($('sqlWizardStatus').textContent,/同名/);
  assert.equal(calls.filter(x=>x.method==='POST').length,0);sourceConflict=false;
  $('sqlWizardName').value='Existing Demo Profile'.replace(/ Profile$/,'');
  profile.name='Existing Demo 資料對應';
  ambiguous=true;await inspect();assert.match($('sqlWizardStatus').textContent,/同名/);assert.equal($('sqlWizardNext').disabled,true);
  ambiguous=false;$('sqlWizardName').value='Demo Package';$('sqlWizardProfile').value='p';await inspect();assert.equal($('sqlWizardNext').textContent,'建立標準欄位對應');
  consent=false;let n=calls.length;await next();assert.equal(calls.length,n);
  consent=true;await next();assert.equal($('sqlWizardNext').textContent,'確認並核准欄位對應');
  badMapping=true;await inspect();assert.equal($('sqlWizardNext').disabled,true);
  badMapping=false;await inspect();await next();assert.equal($('sqlWizardNext').textContent,'確認並啟用資料對應');
  await next();assert.equal($('sqlWizardNext').textContent,'建立 SQL 來源');
  operator=true;await inspect();assert.equal($('sqlWizardNext').textContent,'建立 SQL 來源');
  lost=true;await next();assert.equal($('sqlWizardNext').disabled,true);n=calls.length;await next();assert.equal(calls.length,n);
  await inspect();assert.match($('sqlWizardStatus').textContent,/權限不足/);assert.equal($('sqlWizardNext').disabled,true);
  operator=false;$('sqlWizardProfile').value='';await inspect();assert.equal($('sqlWizardNext').textContent,'確認並啟用 SQL 來源');
  await next();assert.equal($('sqlWizardNext').textContent,'讀取並預覽 SQL');
  operator=true;await inspect();assert.equal($('sqlWizardNext').textContent,'讀取並預覽 SQL');
  truncated=true;await next();assert.equal($('sqlWizardNext').disabled,true);assert.match($('sqlWizardStatus').textContent,/不完整/);
  truncated=false;await inspect();await next();assert.equal($('sqlWizardNext').textContent,'確認並匯入要項包');
  assert.equal($('sqlWizardRows').children[0].children[2].textContent,'<body>');
  await next();assert.match($('sqlWizardStatus').textContent,/首次匯入完成/);
  assert.equal($('sqlWizardDone').hidden,false);
  $('workspaceSchedules').click=()=>navigation.push('schedules');
  fire('sqlWizardOpenPackage');fire('sqlWizardOpenSchedules');
  assert.equal(navigation[0],'s');assert.equal(navigation[1],'schedules');
  assert.deepEqual(clone(navigation[2]),{sourceId:'s',setId:'set',snapshotId:'snap'});
  assert.equal($('sqlWizardNext').disabled,true);
  await inspect();assert.match($('sqlWizardStatus').textContent,/已有有效快照/);assert.equal(calls.filter(x=>x.url===sourcePath+'/s/first-sql-import').length,1);
  assert.equal(calls.filter(x=>x.url===profilePath&&x.method==='POST').length,0);
  $('authToken').value='other';fire('authToken','input');assert.equal($('sqlWizardPreview').hidden,true);assert.equal($('sqlWizardNext').disabled,true);
  console.log('Guided SQL wizard PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
