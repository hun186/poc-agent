'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_version_draft.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,checked:false,hidden:false,children:[],handlers:{},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
Object.entries({svDraftTimezone:'Asia/Taipei',svDraftKind:'daily',svDraftTime:'08:00',svDraftMonthDay:'1',svDraftEvery:'1',svDraftUnit:'minutes',svDraftPolicy:'all_active'}).forEach(([id,v])=>$(id).value=v);
vm.runInNewContext(script,{document:{getElementById:$,createElement:node},window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e](),set=(id,v)=>{$(id).value=v;fire(id,'input');};
const digest='a'.repeat(64),s={schedule_id:'s',name:'nightly',requirement_set_id:'set',enabled:false,active_version_id:null,versions:[]};
async function load(){replies.push({items:[s],limit:20,offset:0});await fire('svDraftLoad');$('svDraftSchedule').value='s';fire('svDraftSchedule','change');replies.push(s);await fire('svDraftRead');}
const preview=()=>JSON.parse($('svDraftPreview').textContent);
(async()=>{
 await fire('svDraftCreate');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');await load();set('svDraftModel','m');
 assert.deepEqual(preview().recurrence,{kind:'daily',local_time:'08:00:00'});
 set('svDraftKind','weekly');assert.equal($('svDraftConfirm').disabled,true);
 $('svDraftDay1').checked=true;fire('svDraftDay1','change');$('svDraftDay5').checked=true;fire('svDraftDay5','change');
 assert.deepEqual(preview().recurrence,{kind:'weekly',local_time:'08:00:00',weekdays:[1,5]});
 set('svDraftKind','monthly');set('svDraftMonthDay','31');assert.deepEqual(preview().recurrence,{kind:'monthly',local_time:'08:00:00',day:31,invalid_day:'last_day'});
 set('svDraftKind','interval');set('svDraftEvery','3');set('svDraftUnit','hours');set('svDraftAnchor','2027-01-01T08:00:00+08:00');
 assert.deepEqual(preview().recurrence,{kind:'interval',every:3,unit:'hours',anchor_at:'2027-01-01T08:00:00+08:00'});
 $('svDraftConfirm').checked=true;fire('svDraftConfirm','change');assert.equal($('svDraftCreate').disabled,false);
 set('svDraftPolicy','changed_only');assert.equal($('svDraftCreate').disabled,true);
 $('svDraftConfirm').checked=true;fire('svDraftConfirm','change');const expected=preview();
 replies.push({schedule_id:'s',schedule_version_id:'v',config_sha256:digest,version_number:1,status:'draft'});
 await fire('svDraftCreate');assert.equal(calls.at(-1).url,'/v1/requirement-schedules/s/versions/drafts');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),expected);assert.match($('svDraftMessage').textContent,/已建立版本草稿/);
 let n=calls.length;await fire('svDraftCreate');assert.equal(calls.length,n);
 await load();$('svDraftConfirm').checked=true;fire('svDraftConfirm','change');replies.push(Promise.reject(new Error('lost')));
 await fire('svDraftCreate');assert.match($('svDraftMessage').textContent,/無法確認版本建立結果/);
 n=calls.length;await fire('svDraftCreate');assert.equal(calls.length,n);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('svDraftLoad');$('authToken').value='test-b';fire('authToken','input');finish({items:[s],limit:20,offset:0});await pending;
 assert.equal($('svDraftSchedule').children.length,1);assert.equal($('svDraftCreate').disabled,true);
 events.pagehide();assert.equal($('svDraftModel').value,'');
 console.log('Schedule recurrence draft simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
