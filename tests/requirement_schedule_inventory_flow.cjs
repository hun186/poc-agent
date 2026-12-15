'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_schedule_inventory.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,hidden:false,children:[],handlers:{},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$,createElement:node},window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.method,'GET');assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e]();
const digest='a'.repeat(64),s={schedule_id:'s',name:'<actual>',requirement_set_id:'set',enabled:false,active_version_id:null,next_run_at:null};
const v={schedule_version_id:'v',version_number:1,status:'draft',config_sha256:digest};
const config={...v,schedule_id:'s',timezone:'Asia/Taipei',recurrence:{kind:'daily',local_time:'09:00:00'},run_policy:'all_active',model:'m'};
const page=(items,offset=0)=>({items,limit:20,offset});
const rowButton=()=>$('scheduleRows').children[0].children.at(-1).children[0].handlers.click();
async function load(){replies.push(page([s]));await fire('scheduleLoad');}
async function open(){replies.push({...s,versions:[v]});await rowButton();$('scheduleVersion').value='v';fire('scheduleVersion','change');}
(async()=>{
 await fire('scheduleLoad');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');
 $('scheduleFilterEnabled').value='false';fire('scheduleFilterEnabled','change');
 $('scheduleFilterSet').value='set';fire('scheduleFilterSet','input');
 await load();assert.equal(calls.at(-1).url,'/v1/requirement-schedules?limit=20&offset=0&enabled=false&requirement_set_id=set');
 assert.match($('scheduleRows').children[0].children[0].textContent,/<actual>/);
 assert.equal($('scheduleNext').disabled,true);
 await open();assert.equal($('scheduleDetails').hidden,false);
 replies.push({...config,config_sha256:'b'.repeat(64)});await fire('scheduleReadVersion');
 assert.equal($('scheduleVersionDetail').textContent,'');
 replies.push(config);await fire('scheduleReadVersion');
 assert.match($('scheduleVersionDetail').textContent,/09:00:00/);
 assert.equal(calls.at(-1).url,'/v1/requirement-schedules/s/versions/v');
 const run={batch_run_id:'run',schedule_id:'s',state:'completed',success_count:3,failure_count:0};
 replies.push(page([{...run,schedule_id:'other'}]));await fire('scheduleLoadRuns');
 assert.equal($('scheduleRunRows').children.length,0);
 replies.push(page(Array.from({length:20},(_,i)=>({...run,batch_run_id:'run'+i}))));await fire('scheduleLoadRuns');
 assert.equal($('scheduleRunNext').disabled,false);
 replies.push(page([run],20));await fire('scheduleRunNext');assert.match(calls.at(-1).url,/offset=20$/);
 assert.equal($('scheduleRunPrev').disabled,false);assert.equal($('scheduleRunNext').disabled,true);
 let finish;replies.push(new Promise(r=>finish=r));const pending=fire('scheduleReadVersion');
 $('authToken').value='test-b';fire('authToken','input');finish(config);await pending;
 assert.equal($('scheduleDetails').hidden,true);assert.equal($('scheduleVersionDetail').textContent,'');
 assert.equal($('scheduleRows').children.length,0);
 replies.push(403);await fire('scheduleLoad');assert.equal($('scheduleReadVersion').disabled,true);
 await load();await open();
 let complete;replies.push(new Promise(r=>complete=r));const inFlight=fire('scheduleReadVersion');
 $('scheduleVersion').value='';fire('scheduleVersion','change');$('scheduleVersion').value='v';fire('scheduleVersion','change');
 complete(config);await inFlight;assert.equal($('scheduleVersionDetail').textContent,'');
 events.pagehide();assert.equal($('scheduleDetails').hidden,true);
 console.log('Schedule inventory simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
