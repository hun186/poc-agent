'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_approval.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,checked:false,hidden:false,handlers:{},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$},window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e](),digest='a'.repeat(64);
const v={schedule_version_id:'v',version_number:1,status:'draft',config_sha256:digest};
const s={schedule_id:'s',name:'nightly',requirement_set_id:'set',enabled:false,active_version_id:null,next_run_at:null,versions:[v]};
const config={...v,schedule_id:'s',timezone:'Asia/Taipei',recurrence:{kind:'daily',local_time:'08:00:00'},run_policy:'all_active',model:'m'};
function select(){$('scheduleMetadata').textContent=JSON.stringify(s);$('scheduleVersion').value='v';fire('scheduleVersion','change');}
async function read(){replies.push(s,config);await fire('scheduleApproveRead');}
(async()=>{
 await fire('scheduleApproveCommit');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');select();
 replies.push({...s,enabled:true});await fire('scheduleApproveRead');assert.equal($('scheduleApproveConfirm').disabled,true);
 replies.push(s,{...config,config_sha256:'b'.repeat(64)});await fire('scheduleApproveRead');assert.equal($('scheduleApproveConfirm').disabled,true);
 await read();assert.match($('scheduleApproveDetail').textContent,/08:00:00/);
 assert.equal($('scheduleApproveCommit').disabled,true);
 $('scheduleApproveConfirm').checked=true;fire('scheduleApproveConfirm','change');assert.equal($('scheduleApproveCommit').disabled,false);
 $('scheduleVersion').value='other';fire('scheduleVersion','change');let n=calls.length;await fire('scheduleApproveCommit');assert.equal(calls.length,n);
 select();await read();$('scheduleApproveConfirm').checked=true;fire('scheduleApproveConfirm','change');
 replies.push({schedule_id:'s',schedule_version_id:'v',version_number:1,config_sha256:digest,status:'approved',enabled:false,next_run_at:null});
 await fire('scheduleApproveCommit');assert.equal(calls.at(-1).url,'/v1/requirement-schedules/s/versions/v/approve-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{config_sha256:digest,expected_active_version_id:null});
 assert.match($('scheduleApproveMessage').textContent,/版本已核准/);
 n=calls.length;await fire('scheduleApproveCommit');assert.equal(calls.length,n);
 await read();$('scheduleApproveConfirm').checked=true;fire('scheduleApproveConfirm','change');replies.push(Promise.reject(new Error('lost')));
 await fire('scheduleApproveCommit');assert.match($('scheduleApproveMessage').textContent,/無法確認/);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('scheduleApproveRead');
 $('authToken').value='test-b';fire('authToken','input');finish(s);await pending;
 assert.equal($('scheduleApproveConfirm').disabled,true);assert.equal($('scheduleApproveDetail').textContent,'');
 events.pagehide();assert.equal($('scheduleApproveCommit').disabled,true);
 console.log('Schedule reviewed approval simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
