'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_draft.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,checked:false,children:[],handlers:{},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$,createElement:node},window:{addEventListener:(k,f)=>events[k]=f},
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e]();
const set={requirement_set_id:'set',source_id:'src',active_snapshot_id:'snap',name:'<set>'};
const src={source_id:'src',enabled:true,source_type:'sql_query',source_mode:'authoritative_snapshot',name:'source'};
async function load(){replies.push({items:[set,{...set,requirement_set_id:'empty',active_snapshot_id:null},{...set,requirement_set_id:'disabled',source_id:'off'}]},{items:[src,{...src,source_id:'off',enabled:false}]});await fire('scheduleDraftLoad');}
function select(){ $('scheduleDraftSet').value='set';fire('scheduleDraftSet','change');$('scheduleDraftName').value='nightly';fire('scheduleDraftName','input');}
(async()=>{
 await fire('scheduleDraftCreate');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');await load();
 assert.equal($('scheduleDraftSet').children.length,2);
 assert.match($('scheduleDraftSet').children[1].textContent,/<set>/);
 select();assert.equal($('scheduleDraftCreate').disabled,true);
 $('scheduleDraftConfirm').checked=true;fire('scheduleDraftConfirm','change');
 assert.equal($('scheduleDraftCreate').disabled,false);
 $('scheduleDraftName').value='changed';fire('scheduleDraftName','input');
 assert.equal($('scheduleDraftCreate').disabled,true);
 select();$('scheduleDraftConfirm').checked=true;fire('scheduleDraftConfirm','change');
 replies.push({schedule_id:'s',name:'nightly',requirement_set_id:'set',enabled:false,active_version_id:null,next_run_at:null});
 await fire('scheduleDraftCreate');
 assert.equal(calls.at(-1).url,'/v1/requirement-schedules/drafts');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{name:'nightly',requirement_set_id:'set',source_id:'src',snapshot_id:'snap'});
 assert.match($('scheduleDraftMessage').textContent,/已建立停用草稿/);
 let n=calls.length;await fire('scheduleDraftCreate');assert.equal(calls.length,n);
 await load();select();$('scheduleDraftConfirm').checked=true;fire('scheduleDraftConfirm','change');
 replies.push(Promise.reject(new Error('lost response')));await fire('scheduleDraftCreate');
 assert.match($('scheduleDraftMessage').textContent,/無法確認草稿建立結果/);
 n=calls.length;await fire('scheduleDraftCreate');assert.equal(calls.length,n);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('scheduleDraftLoad');
 $('authToken').value='test-b';fire('authToken','input');finish({items:[set]});await pending;
 assert.equal($('scheduleDraftSet').children.length,1);assert.equal($('scheduleDraftCreate').disabled,true);
 events.pagehide();assert.equal($('scheduleDraftName').value,'');
 console.log('Schedule draft simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
