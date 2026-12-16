'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const nodes=new Map();
function node(){return {value:'',textContent:'',checked:false,hidden:false,disabled:false,children:[],events:{},attrs:{},
 addEventListener(k,fn){this.events[k]=fn;},setAttribute(k,v){this.attrs[k]=v;},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},append(...x){this.children.push(...x);}};}
const $=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
const handlers={},calls=[],rows=Array.from({length:21},(_,i)=>({snapshot_id:'snap',title:'要項'+i,prompt_content:'內容'+i,external_item_id:String(i)}));
const responses={
 '/v1/requirement-sources':{items:[{source_id:'src',name:'現有來源',source_type:'sql_query',enabled:true},{source_id:'old',name:'舊來源',source_type:'sql_query',enabled:false}]},
 '/v1/requirement-sources/src':{source_id:'src',source_type:'sql_query',name:'現有來源',enabled:true,import_profile_id:'prof'},
 '/v1/requirement-import-profiles/prof':{profile_id:'prof',name:'資料規則'},
 '/v1/requirement-sets':{items:[{requirement_set_id:'set',source_id:'src',active_snapshot_id:'snap'}]},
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
 await $('sourceBrowserLoad').events.click();assert.equal($('sourceBrowserSelect').children.length,2);
 $('sourceBrowserAll').checked=true;$('sourceBrowserAll').events.change();assert.equal($('sourceBrowserSelect').children.length,3);
 $('sourceBrowserSelect').value='src';$('sourceBrowserSelect').events.change();
 await $('sourceBrowserRead').events.click();assert.equal($('sourceBrowserRows').children.length,20);
 assert.equal($('sourceBrowserRows').children[0].children[2].textContent,'內容0');
 $('sourceBrowserNext').events.click();assert.equal($('sourceBrowserRows').children.length,1);
 assert.equal($('sourceBrowserRows').children[0].children[2].textContent,'內容20');
 $('authToken').value='other';$('authToken').events.input();assert.equal($('sourceBrowserItems').hidden,true);assert.equal($('sourceBrowserRows').children.length,0);
 assert.equal(calls.length,6);
 console.log('Requirement workspace: PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
