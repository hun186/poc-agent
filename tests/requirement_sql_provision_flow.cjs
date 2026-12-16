'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.join(__dirname,'..');
const script=fs.readFileSync(path.join(root,'sra_api/static/requirement_sql_provision.js'),'utf8');
const template=JSON.parse(fs.readFileSync(path.join(root,'config/requirements/import_profile.requirement_demo.sql_rows.v1.example.json'),'utf8'));
function node(){return {value:'',textContent:'',disabled:false,children:[],handlers:{},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;},dispatchEvent(e){this.dispatched=e.type;},focus(){this.focused=true;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
let consent=true;
vm.runInNewContext(script,{document:{getElementById:$,createElement:node},window:{confirm:()=>consent,addEventListener:(k,f)=>events[k]=f},Event:class{constructor(type){this.type=type;}},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,event='click')=>$(id).handlers[event]();
const p={profile_id:'prof',name:'<script>name</script>',enabled:false};
const s={source_id:'src',name:'source',enabled:true,source_type:'sql_query',source_mode:'authoritative_snapshot'};
async function load(extra=[]){replies.push({items:[p]},{items:[s,{...s,source_id:'off',enabled:false},...extra]});await fire('sqlProvisionLoad');}
(async()=>{
 assert.equal(calls.length,0);await fire('sqlProvisionCreateProfile');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');await load();
 assert.match($('sqlProvisionProfile').children[1].textContent,/<script>/);
 assert.equal($('sqlProvisionSource').children.length,3);
 assert.match($('sqlProvisionSource').children[2].textContent,/停用/);
 $('sqlProvisionSource').value='off';fire('sqlProvisionSource','change');
 assert.equal($('sqlProvisionUseSource').disabled,true);fire('sqlProvisionUseSource');
 assert.equal($('sqlSourceId').value,'');
 $('sqlProvisionSource').value='src';fire('sqlProvisionSource','change');fire('sqlProvisionUseSource');
 assert.equal($('sqlSourceId').value,'src');assert.equal($('sqlSourceId').dispatched,'input');
 assert.equal($('sqlSourceId').focused,true);
 $('sqlProvisionProfileName').value='new';consent=false;await fire('sqlProvisionCreateProfile');assert.equal(calls.length,2);
 consent=true;replies.push({profile_id:'new',enabled:false});await fire('sqlProvisionCreateProfile');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{name:'new',description:'',enabled:false});
 const n=calls.length;await fire('sqlProvisionCreateProfile');assert.equal(calls.length,n);
 await load();$('sqlProvisionProfile').value='prof';fire('sqlProvisionProfile','change');
 replies.push({profile_id:'prof',profile_version_id:'pv',status:'draft'});await fire('sqlProvisionDraft');
 assert.equal(calls.at(-1).url,'/v1/requirement-import-profiles/prof/versions');assert.deepEqual(JSON.parse(calls.at(-1).options.body),{profile:template});
 await load();$('sqlProvisionProfile').value='prof';$('sqlProvisionSourceName').value='new source';
 $('sqlProvisionConnection').value='upstream';$('sqlProvisionQuery').value='SELECT * FROM table';
 const n2=calls.length;await fire('sqlProvisionCreateSource');assert.equal(calls.length,n2);
 $('sqlProvisionQuery').value='reviewed';replies.push({source_id:'newsrc',enabled:false,import_profile_id:'prof',source_type:'sql_query'});await fire('sqlProvisionCreateSource');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{name:'new source',source_type:'sql_query',source_mode:'authoritative_snapshot',source_config:{connection_ref:'upstream',query_ref:'reviewed'},import_profile_id:'prof',enabled:false});
 // A committed create may lose its HTTP response. Do not automatically retry; the
 // freshly read disabled source must remain visible, but cannot enter first import.
 await load();$('sqlProvisionProfile').value='prof';$('sqlProvisionSourceName').value='lost response';
 replies.push(Promise.reject(new Error('response lost')));await fire('sqlProvisionCreateSource');
 assert.match($('sqlProvisionStatus').textContent,/無法確認建立結果/);
 assert.equal($('sqlProvisionCreateSource').disabled,true);
 const lostCount=calls.length;await fire('sqlProvisionCreateSource');assert.equal(calls.length,lostCount);
 const committed={...s,source_id:'committed',name:'lost response',import_profile_id:'prof',enabled:false};
 await load([committed,{...s,source_id:'unknown',enabled:null},{...s,source_id:'other',source_type:'excel'}]);
 assert.equal(calls.length,lostCount+2);
 const found=$('sqlProvisionSource').children.find(x=>x.value==='committed');
 assert.ok(found);assert.match(found.textContent,/lost response \/ committed \/ Profile: prof（停用）/);
 assert.equal($('sqlProvisionSource').children.some(x=>x.value==='other'),false);
 for(const id of ['committed','unknown']){
  $('sqlProvisionSource').value=id;fire('sqlProvisionSource','change');assert.equal($('sqlProvisionUseSource').disabled,true);
  fire('sqlProvisionUseSource');assert.equal($('sqlSourceId').value,'src');
 }
 $('sqlProvisionSource').value='src';fire('sqlProvisionSource','change');assert.equal($('sqlProvisionUseSource').disabled,false);
 fire('sqlProvisionUseSource');assert.equal($('sqlSourceId').value,'src');
 const disabled={...s,source_id:'enable',enabled:false,import_profile_id:'prof'};
 const review={...disabled,profile_version_id:'pv',profile_sha256:'b'.repeat(64),review_sha256:'a'.repeat(64),
  source_config:{connection_ref:'upstream',query_ref:'reviewed'},profile:template};
 await load([disabled]);$('sqlProvisionSource').value='enable';fire('sqlProvisionSource','change');
 assert.equal($('sqlProvisionEnableSource').disabled,true);
 let finishReview;replies.push(new Promise(r=>finishReview=r));const inFlight=fire('sqlProvisionReviewSource');
 $('sqlProvisionSource').value='src';fire('sqlProvisionSource','change');
 $('sqlProvisionSource').value='enable';fire('sqlProvisionSource','change');
 finishReview(review);await inFlight;assert.equal($('sqlProvisionEnableDetail').textContent,'');
 assert.equal($('sqlProvisionEnableConfirm').disabled,true);
 const before=calls.length;await fire('sqlProvisionEnableSource');assert.equal(calls.length,before);
 replies.push(review);await fire('sqlProvisionReviewSource');
 assert.match($('sqlProvisionEnableDetail').textContent,/reviewed/);
 assert.equal($('sqlProvisionEnableSource').disabled,true);
 $('sqlProvisionEnableConfirm').checked=true;fire('sqlProvisionEnableConfirm','change');
 assert.equal($('sqlProvisionEnableSource').disabled,false);
 $('sqlProvisionSource').value='src';fire('sqlProvisionSource','change');
 await fire('sqlProvisionEnableSource');assert.equal(calls.length,before+1);
 $('sqlProvisionSource').value='enable';fire('sqlProvisionSource','change');replies.push(review);await fire('sqlProvisionReviewSource');
 $('sqlProvisionEnableConfirm').checked=true;fire('sqlProvisionEnableConfirm','change');
 replies.push({source_id:'enable',import_profile_id:'prof',profile_version_id:'pv',review_sha256:review.review_sha256,enabled:true});
 await fire('sqlProvisionEnableSource');
 assert.equal(calls.at(-1).url,'/v1/requirement-sources/enable/enable-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{review_sha256:review.review_sha256});
 assert.match($('sqlProvisionStatus').textContent,/已啟用來源/);
 const after=calls.length;await fire('sqlProvisionEnableSource');assert.equal(calls.length,after);
 await load([disabled]);$('sqlProvisionSource').value='enable';fire('sqlProvisionSource','change');replies.push(review);await fire('sqlProvisionReviewSource');
 $('sqlProvisionEnableConfirm').checked=true;fire('sqlProvisionEnableConfirm','change');
 replies.push(Promise.reject(new Error('lost enable response')));await fire('sqlProvisionEnableSource');
 assert.match($('sqlProvisionStatus').textContent,/無法確認來源啟用結果/);
 const lost=calls.length;await fire('sqlProvisionEnableSource');assert.equal(calls.length,lost);
 await load([{...disabled,enabled:true}]);$('sqlProvisionSource').value='enable';fire('sqlProvisionSource','change');
 assert.equal($('sqlProvisionReviewSource').disabled,true);assert.equal($('sqlProvisionUseSource').disabled,false);
 await load();$('sqlProvisionProfileName').value='retry';replies.push(403);await fire('sqlProvisionCreateProfile');assert.equal($('sqlProvisionCreateProfile').disabled,true);
 const n3=calls.length;await fire('sqlProvisionCreateProfile');assert.equal(calls.length,n3);
 let resolve;replies.push(new Promise(r=>resolve=r));const pending=fire('sqlProvisionLoad');
 $('authToken').value='test-b';fire('authToken','input');resolve({items:[p]});await pending;
 assert.equal(calls.length,n3+1);assert.equal($('sqlProvisionProfile').children.length,1);assert.equal($('sqlProvisionCreateProfile').disabled,true);
 events.pagehide();assert.equal($('sqlProvisionSource').children.length,1);
 console.log('SQL draft provisioning simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
