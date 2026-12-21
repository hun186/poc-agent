'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_maintenance.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,checked:false,hidden:false,handlers:{},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$},CustomEvent:class {},window:{dispatchEvent(){},addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:true,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e]();
const s={schedule_id:'s',requirement_set_id:'set',name:'old',active_version_id:'v',enabled:true,next_run_at:'2027-01-01T00:00:00Z'};
const off={...s,enabled:false,next_run_at:null};
async function read(row){replies.push(row);await fire('scheduleMaintainRead');}
const confirm=()=>{$('scheduleMaintainConfirm').checked=true;fire('scheduleMaintainConfirm','change');};
(async()=>{
 await fire('scheduleMaintainDisable');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');$('scheduleMetadata').textContent=JSON.stringify(s);
 await read(s);confirm();assert.equal($('scheduleMaintainDisable').disabled,false);assert.equal($('scheduleMaintainRename').disabled,true);
 replies.push(off,off);await fire('scheduleMaintainDisable');assert.equal(calls.at(-2).url,'/v1/requirement-schedules/s/disable-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-2).options.body),{requirement_set_id:'set',expected_name:'old',expected_active_version_id:'v'});
 assert.match($('scheduleMaintainMessage').textContent,/既有批次未取消/);
 let n=calls.length;await fire('scheduleMaintainDisable');assert.equal(calls.length,n);
 await read(off);$('scheduleMaintainName').value='new';fire('scheduleMaintainName','input');confirm();
 assert.equal($('scheduleMaintainRename').disabled,false);assert.equal($('scheduleMaintainDisable').disabled,true);
 $('scheduleMaintainName').value='changed';fire('scheduleMaintainName','input');assert.equal($('scheduleMaintainRename').disabled,true);
 $('scheduleMaintainName').value='new';fire('scheduleMaintainName','input');confirm();replies.push({...off,name:'new'},{...off,name:'new'});await fire('scheduleMaintainRename');
 assert.equal(calls.at(-2).url,'/v1/requirement-schedules/s/rename-reviewed');assert.equal(JSON.parse(calls.at(-2).options.body).new_name,'new');
 await read(s);confirm();replies.push(Promise.reject(Error('lost')));await fire('scheduleMaintainDisable');
 assert.match($('scheduleMaintainMessage').textContent,/無法確認/);n=calls.length;await fire('scheduleMaintainDisable');assert.equal(calls.length,n);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('scheduleMaintainRead');$('authToken').value='test-b';fire('authToken','input');finish(s);await pending;
 assert.equal($('scheduleMaintainConfirm').disabled,true);assert.equal($('scheduleMaintainDetail').textContent,'');events.pagehide();
 console.log('Schedule maintenance simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
