'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_enable.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,checked:false,hidden:false,handlers:{},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$},window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e](),digest='a'.repeat(64);
const s={schedule_id:'s',requirement_set_id:'set',enabled:false,active_version_id:'v'};
const review={...s,api_refresh_configured:true,local_worker_refresh_observed:true,schedule_version_id:'v',config_sha256:digest,timezone:'Asia/Taipei',recurrence:{kind:'daily',local_time:'08:00:00'},run_policy:'all_active',model:'m',
 source_id:'src',snapshot_id:'snap',source_config:{connection_ref:'upstream',query_ref:'reviewed'},profile_id:'p',profile_version_id:'pv',profile_sha256:digest,review_sha256:digest};
function select(){$('scheduleMetadata').textContent=JSON.stringify(s);$('scheduleVersion').value='v';fire('scheduleVersion','change');}
async function read(){replies.push(review);await fire('scheduleEnableRead');}
(async()=>{
 await fire('scheduleEnableCommit');assert.equal(calls.length,0);$('authToken').value='test-a';fire('authToken','input');select();
 replies.push({...review,schedule_version_id:'other'});await fire('scheduleEnableRead');assert.equal($('scheduleEnableConfirm').disabled,true);
 replies.push({...review,api_refresh_configured:false});await fire('scheduleEnableRead');assert.equal($('scheduleEnableConfirm').disabled,true);
 replies.push({...review,local_worker_refresh_observed:false});await fire('scheduleEnableRead');assert.equal($('scheduleEnableConfirm').disabled,true);
 await read();assert.match($('scheduleEnableDetail').textContent,/snap/);assert.equal($('scheduleEnableCommit').disabled,true);
 $('scheduleEnableConfirm').checked=true;fire('scheduleEnableConfirm','change');assert.equal($('scheduleEnableCommit').disabled,false);
 $('scheduleVersion').value='other';fire('scheduleVersion','change');let n=calls.length;await fire('scheduleEnableCommit');assert.equal(calls.length,n);
 select();await read();$('scheduleEnableConfirm').checked=true;fire('scheduleEnableConfirm','change');
 replies.push({schedule_id:'s',schedule_version_id:'v',review_sha256:digest,enabled:true,next_run_at:'2027-01-01T00:00:00+00:00'});
 await fire('scheduleEnableCommit');assert.equal(calls.at(-1).url,'/v1/requirement-schedules/s/enable-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{review_sha256:digest});assert.match($('scheduleEnableMessage').textContent,/已啟用/);
 n=calls.length;await fire('scheduleEnableCommit');assert.equal(calls.length,n);
 await read();$('scheduleEnableConfirm').checked=true;fire('scheduleEnableConfirm','change');replies.push(Promise.reject(new Error('lost')));
 await fire('scheduleEnableCommit');assert.match($('scheduleEnableMessage').textContent,/無法確認/);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('scheduleEnableRead');$('authToken').value='test-b';fire('authToken','input');finish(review);await pending;
 assert.equal($('scheduleEnableConfirm').disabled,true);assert.equal($('scheduleEnableDetail').textContent,'');
 events.pagehide();assert.equal($('scheduleEnableCommit').disabled,true);
 console.log('Schedule reviewed enable simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
