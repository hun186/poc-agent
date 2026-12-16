'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const nodes=new Map();
function node(){return {value:'',textContent:'',checked:false,hidden:false,disabled:false,children:[],events:{},attrs:{},
 addEventListener(k,fn){this.events[k]=fn;},setAttribute(k,v){this.attrs[k]=v;},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},append(...x){this.children.push(...x);}};}
const $=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
const handlers={},calls=[],rows=Array.from({length:21},(_,i)=>({snapshot_id:'snap',title:'要項'+i,prompt_content:'內容'+i,external_item_id:String(i)}));
const responses={
 '/v1/requirement-sources':{items:[{source_id:'src',name:'現有來源',source_type:'sql_query',enabled:true},{source_id:'old',name:'舊來源',source_type:'sql_query',enabled:false},{source_id:'excel',name:'E2E Excel',source_type:'manual_upload',enabled:true}]},
 '/v1/requirement-sources/src':{source_id:'src',source_type:'sql_query',name:'現有來源',enabled:true,import_profile_id:'prof'},
 '/v1/requirement-sources/excel':{source_id:'excel',source_type:'manual_upload',name:'E2E Excel',enabled:true,import_profile_id:'prof'},
 '/v1/requirement-snapshots/excelsnap':{snapshot_id:'excelsnap',requirement_set_id:'excelset'},
 '/v1/requirement-snapshots/excelsnap/items':{items:[{snapshot_id:'excelsnap',title:'Excel 項目',prompt_content:'Excel 全文',external_item_id:'E1'}]},
 '/v1/requirement-import-profiles/prof':{profile_id:'prof',name:'資料規則'},
 '/v1/requirement-sets':{items:[{requirement_set_id:'set',name:'測試要項包',source_id:'src',active_snapshot_id:'snap'},{requirement_set_id:'excelset',name:'Excel 要項包',source_id:'excel',active_snapshot_id:'excelsnap'}]},
 '/v1/requirement-snapshots/snap':{snapshot_id:'snap',requirement_set_id:'set'},
 '/v1/requirement-snapshots/snap/items':{items:rows}
};
$('authToken').value='fixture';
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_workspace.js'),'utf8'),{
 document:{getElementById:$,createElement:node},window:{addEventListener(k,fn){handlers[k]=fn;}},
 fetch:async(p,o)=>{calls.push(p);assert.equal(o.method,'GET');assert.equal(o.headers.Authorization,'Bearer fixture');return {ok:true,json:async()=>responses[p]};}
});
(async()=>{
 $('workspaceSetup').events.click();assert.equal($('workspaceSourcesPanel').hidden,true);assert.equal($('workspaceSetupPanel').hidden,false);
 await $('sourceBrowserLoad').events.click();assert.equal($('sourceBrowserSelect').children.length,3);
 assert.match($('sourceBrowserSelect').children[1].textContent,/測試要項包/);
 $('sourceBrowserType').value='sql_query';$('sourceBrowserType').events.change();assert.equal($('sourceBrowserSelect').children.length,2);
 $('sourceBrowserAll').checked=true;$('sourceBrowserAll').events.change();assert.equal($('sourceBrowserSelect').children.length,3);
 $('sourceBrowserSelect').value='src';$('sourceBrowserSelect').events.change();
 await $('sourceBrowserRead').events.click();assert.equal($('sourceBrowserRows').children.length,20);
 assert.equal($('sourceBrowserRows').children[0].children[2].textContent,'內容0');
 $('sourceBrowserNext').events.click();assert.equal($('sourceBrowserRows').children.length,1);
 assert.equal($('sourceBrowserRows').children[0].children[2].textContent,'內容20');
 $('sourceBrowserType').value='manual_upload';$('sourceBrowserType').events.change();
 assert.equal($('sourceBrowserSelect').children.length,2);
 $('sourceBrowserSelect').value='excel';$('sourceBrowserSelect').events.change();
 await $('sourceBrowserRead').events.click();
 assert.equal($('sourceBrowserRows').children[0].children[2].textContent,'Excel 全文');
 $('authToken').value='other';$('authToken').events.input();assert.equal($('sourceBrowserItems').hidden,true);assert.equal($('sourceBrowserRows').children.length,0);
 assert.equal(calls.length,12);
 console.log('Requirement workspace: PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
