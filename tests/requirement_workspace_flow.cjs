'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const nodes=new Map();
function node(){return {value:'',textContent:'',checked:false,hidden:false,disabled:false,children:[],events:{},attrs:{},
 addEventListener(k,fn){this.events[k]=fn;},setAttribute(k,v){this.attrs[k]=v;},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},append(...x){this.children.push(...x);},
 dispatchEvent(event){this.events[event.type]?.();},focus(){this.focused=true;}};}
const $=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
const handlers={},calls=[],rows=Array.from({length:21},(_,i)=>({snapshot_id:'snap',title:'要項'+i,prompt_content:'內容'+i,external_item_id:String(i)}));
const responses={
 '/v1/requirement-sources':{items:[{source_id:'src',name:'現有來源',source_type:'sql_query',enabled:true,inventory_origin:'production'},{source_id:'old',name:'舊來源',source_type:'sql_query',enabled:false},{source_id:'excel',name:'E2E Excel',source_type:'manual_upload',enabled:true}]},
 '/v1/requirement-sources/src':{source_id:'src',source_type:'sql_query',name:'現有來源',enabled:true,import_profile_id:'prof'},
 '/v1/requirement-sources/src/live-preview':{source_id:'src',profile_version_id:'pv',observed_at:'2026-12-16T00:00:00Z',row_count:2,accepted_count:2,diagnostic_count:0,has_errors:false,returned_count:1,truncated:true,items:[{external_item_id:'L1',title:'即時要項',prompt_content:'即時內容'}]},
 '/v1/requirement-sources/excel':{source_id:'excel',source_type:'manual_upload',name:'E2E Excel',enabled:true,import_profile_id:'prof'},
 '/v1/requirement-snapshots/excelsnap':{snapshot_id:'excelsnap',requirement_set_id:'excelset'},
 '/v1/requirement-snapshots/excelsnap/items':{items:[{snapshot_id:'excelsnap',title:'Excel 項目',prompt_content:'Excel 全文',external_item_id:'E1'}]},
 '/v1/requirement-import-profiles/prof':{profile_id:'prof',name:'資料規則'},
 '/v1/requirement-sets':{items:[{requirement_set_id:'set',name:'測試要項包',source_id:'src',active_snapshot_id:'snap',inventory_origin:'test'},{requirement_set_id:'excelset',name:'Excel 要項包',source_id:'excel',active_snapshot_id:'excelsnap'}]},
 '/v1/requirement-snapshots/snap':{snapshot_id:'snap',requirement_set_id:'set'},
 '/v1/requirement-snapshots/snap/items':{items:rows}
};
$('authToken').value='fixture';
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_workspace.js'),'utf8'),{
 document:{getElementById:$,createElement:node},window:{addEventListener(k,fn){handlers[k]=fn;}},Event,
 fetch:async(p,o)=>{calls.push(p);assert.equal(o.method,'GET');assert.equal(o.headers.Authorization,'Bearer fixture');return {ok:true,json:async()=>responses[p]};}
});
(async()=>{
 $('workspaceSetup').events.click();assert.equal($('workspaceSourcesPanel').hidden,true);assert.equal($('workspaceSetupPanel').hidden,false);
 await $('sourceBrowserLoad').events.click();assert.equal($('sourceBrowserSelect').children.length,3);
 assert.match($('sourceBrowserSelect').children[1].textContent,/來源正式／要項包測試/);
 assert.match($('sourceBrowserSelect').children[2].textContent,/來源未知／要項包未知/);
 assert.equal($('sourceBrowserInventoryRows').children.length,2);
 $('sourceBrowserOrigin').value='package:test';$('sourceBrowserOrigin').events.change();
 assert.deepEqual($('sourceBrowserSelect').children.map(option=>option.value),['','src']);
 $('sourceBrowserOrigin').value='source:unknown';$('sourceBrowserOrigin').events.change();
 assert.deepEqual($('sourceBrowserSelect').children.map(option=>option.value),['','excel']);
 $('sourceBrowserOrigin').value='';$('sourceBrowserOrigin').events.change();
 $('sourceBrowserType').value='sql_query';$('sourceBrowserType').events.change();assert.equal($('sourceBrowserSelect').children.length,2);
 $('sourceBrowserAll').checked=true;$('sourceBrowserAll').events.change();assert.equal($('sourceBrowserSelect').children.length,3);
 $('sourceBrowserSelect').value='src';$('sourceBrowserSelect').events.change();
 await $('sourceBrowserRead').events.click();assert.equal($('sourceBrowserRows').children.length,20);
 assert.equal($('sourceBrowserRows').children[0].children[2].children[0].children[1].textContent,'內容0');
 $('sourceBrowserNext').events.click();assert.equal($('sourceBrowserRows').children.length,1);
 assert.equal($('sourceBrowserRows').children[0].children[2].children[0].children[1].textContent,'內容20');
 await $('sourceBrowserLive').events.click();
 assert.equal($('sourceBrowserItemsTitle').textContent,'即時 SQL 預覽（未匯入）');
 assert.equal($('sourceBrowserRows').children[0].children[2].children[0].children[1].textContent,'即時內容');
 assert.match($('sourceBrowserStatus').textContent,/容量限制/);
 $('sourceBrowserType').value='manual_upload';$('sourceBrowserType').events.change();
 assert.equal($('sourceBrowserSelect').children.length,2);
 $('sourceBrowserSelect').value='excel';$('sourceBrowserSelect').events.change();
 assert.equal($('sourceBrowserLive').disabled,true);
 await $('sourceBrowserRead').events.click();
 assert.equal($('sourceBrowserRows').children[0].children[2].children[0].children[1].textContent,'Excel 全文');
 assert.equal(calls.length,13);

 const authoritative={source_type:'sql_query',source_mode:'authoritative_snapshot',enabled:true};
 responses['/v1/requirement-sources'].items.push(
  {...authoritative,source_id:'ready',name:'待匯入 SQL'},
  {...authoritative,source_id:'existing',name:'已有集合的 SQL'},
  {...authoritative,source_id:'off',enabled:false},
 );
 responses['/v1/requirement-sets'].items.push({requirement_set_id:'emptyset',source_id:'existing'});
 $('sourceBrowserType').value='sql_query';
 $('sourceBrowserSnapshot').value='missing';
 await $('sourceBrowserLoad').events.click();
 assert.deepEqual($('sourceBrowserSelect').children.map(option=>option.value),['','old','ready','existing','off']);
 const select=id=>{$('sourceBrowserSelect').value=id;$('sourceBrowserSelect').events.change();};
 const shortcut=$('sourceBrowserFirstImport');
 for (const id of ['old','existing','off']) {
  select(id);
  assert.equal(shortcut.hidden,true);
  shortcut.events.click();
  assert.equal($('sqlSourceId').value,'');
 }
 select('ready');assert.equal(shortcut.hidden,false);
 let reset=0;
 $('sqlSourceId').addEventListener('input',()=>{reset++;});
 const beforeHandoff=calls.length;
 $('workspaceSources').events.click();shortcut.events.click();
 assert.equal($('workspaceSetupPanel').hidden,false);
 assert.equal($('sqlSourceId').value,'ready');assert.equal($('sqlSourceId').focused,true);
 assert.equal(reset,1);assert.equal(calls.length,beforeHandoff);
 $('sourceBrowserSnapshot').value='saved';$('sourceBrowserSnapshot').events.change();
 assert.deepEqual($('sourceBrowserSelect').children.map(option=>option.value),['','src']);
 assert.equal(shortcut.hidden,true);

 const linkedSchedules=$('sourceBrowserSchedules');
 const statusText=()=>$('sourceBrowserStatus').textContent;
 const details=()=>$('sourceBrowserDetails').children.map(node=>node.textContent);
 const schedulePath='/v1/requirement-schedules?limit=1&offset=0&requirement_set_id=set';
 const enabledPath=schedulePath+'&enabled=true';
 const page=(...items)=>({items,limit:1,offset:0});
 const schedule={schedule_id:'scheduled',requirement_set_id:'set',enabled:true,name:'<b>每週報告</b>'};
 assert.equal(linkedSchedules.disabled,true);
 select('src');assert.equal(linkedSchedules.disabled,false);
 responses[enabledPath]=page(schedule);
 let start=calls.length;
 await linkedSchedules.events.click();
 assert.deepEqual(calls.slice(start),['/v1/requirement-sets',enabledPath]);
 assert.ok(details().includes('<b>每週報告</b>'));
 assert.equal(details().at(-1),'啟用');

 responses[enabledPath]=page();
 responses[schedulePath]=page({...schedule,enabled:false});
 start=calls.length;
 await linkedSchedules.events.click();
 assert.deepEqual(calls.slice(start),['/v1/requirement-sets',enabledPath,schedulePath]);
 assert.equal(details().at(-1),'停用');
 responses[schedulePath]=page();
 await linkedSchedules.events.click();
 assert.equal(statusText(),'本次查無關聯排程。');
 assert.equal(details().includes('排程狀態'),false);

 responses[enabledPath]=page({...schedule,requirement_set_id:'other'});
 await linkedSchedules.events.click();
 assert.match(statusText(),/無法確認/);
 assert.equal($('sourceBrowserDetails').hidden,true);

 $('sourceBrowserSnapshot').value='';$('sourceBrowserSnapshot').events.change();
 select('ready');
 start=calls.length;
 await linkedSchedules.events.click();
 assert.deepEqual(calls.slice(start),['/v1/requirement-sets']);
 assert.equal(statusText(),'此來源尚無要項集合。');

 select('src');
 let finish;
 responses[enabledPath]=new Promise(resolve=>{finish=resolve;});
 const pending=linkedSchedules.events.click();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls.at(-1),enabledPath);
 $('authToken').value='other';$('authToken').events.input();
 start=calls.length;
 finish(page());
 await pending;
 assert.equal(calls.length,start);
 assert.equal(linkedSchedules.disabled,true);
 assert.equal($('sourceBrowserDetails').hidden,true);
 assert.equal($('sourceBrowserItems').hidden,true);assert.equal($('sourceBrowserRows').children.length,0);
 assert.equal($('sourceBrowserSnapshot').value,'');assert.equal(shortcut.disabled,true);
 // Successful reads with no matching SQL are distinct from filtered or failed reads.
 $('authToken').value='fixture';$('authToken').events.input();
 responses['/v1/requirement-sources']={items:[{source_id:'excel',source_type:'manual_upload',enabled:true}]};
 responses['/v1/requirement-sets']={items:[]};
 $('sourceBrowserType').value='sql_query';
 await $('sourceBrowserLoad').events.click();
 assert.match(statusText(),/沒有已註冊 SQL 來源/);
 const setup=$('sourceBrowserSetupShortcut');
 assert.equal(setup.disabled,false);
 start=calls.length;setup.events.click();
 assert.equal($('workspaceSetupPanel').hidden,false);assert.equal(calls.length,start);
 responses['/v1/requirement-sources']={items:[{source_id:'off',source_type:'sql_query',enabled:false}]};
 await $('sourceBrowserLoad').events.click();
 assert.match(statusText(),/皆已停用/);assert.equal(setup.disabled,true);
 responses['/v1/requirement-sources']=undefined;
 await $('sourceBrowserLoad').events.click();
 assert.match(statusText(),/無法讀取來源清單/);assert.equal(setup.disabled,true);
 responses['/v1/requirement-sources']={items:[]};
 await $('sourceBrowserLoad').events.click();
 assert.match(statusText(),/沒有已註冊來源/);
 responses['/v1/requirement-sources']={items:[{source_id:'src',source_type:'sql_query',enabled:true}]};
 responses['/v1/requirement-sets']={items:[{requirement_set_id:'set',source_id:'src',active_snapshot_id:'snap'}]};
 await handlers['sraf-open-requirement-package']({detail:'src'});
 assert.equal($('workspaceSourcesPanel').hidden,false);
 assert.equal($('sourceBrowserSelect').value,'src');
 console.log('Requirement workspace: PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
