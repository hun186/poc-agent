'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../sra_api/static/requirement_sql_profile_review.js'),'utf8');
function node(){return {value:'',textContent:'',disabled:false,hidden:false,checked:false,children:[],handlers:{},replaceChildren(){this.children=[];},appendChild(x){this.children.push(x);},addEventListener(k,f){this.handlers[k]=f;}};}
const nodes={},$=id=>nodes[id]??(nodes[id]=node()),calls=[],replies=[],events={};
vm.runInNewContext(script,{document:{getElementById:$,createElement:node},window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
 fetch:async(url,options)=>{calls.push({url,options});assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.cache,'no-store');assert.ok(replies.length);const x=await replies.shift();return {ok:x!==403,status:x===403?403:200,json:async()=>x};}});
const fire=(id,e='click')=>$(id).handlers[e]();
const digest='a'.repeat(64),p={profile_id:'prof',name:'profile',enabled:false,active_version_id:null};
const version={profile_id:'prof',profile_version_id:'pv',version_number:1,profile_sha256:digest,status:'draft',format:'sql_rows',source_mode:'authoritative_snapshot'};
const document={format:'sql_rows',source_mode:'authoritative_snapshot',mapping:{title:{source:'<actual>'}}};
const review={...version,profile:document};
async function load(profile=p,v=version){replies.push({items:[profile]});await fire('sqlReviewLoad');$('sqlReviewProfile').value='prof';fire('sqlReviewProfile','change');replies.push({...profile,versions:[v]});await fire('sqlReviewVersions');$('sqlReviewVersion').value='pv';fire('sqlReviewVersion','change');}
async function read(r=review){replies.push(r);await fire('sqlReviewRead');}
(async()=>{
 assert.equal(calls.length,0);await fire('sqlReviewApprove');assert.equal(calls.length,0);
 $('authToken').value='test-a';fire('authToken','input');
 await load();await read({...review,profile_sha256:'b'.repeat(64)});assert.equal($('sqlReviewApprove').disabled,true);assert.equal($('sqlReviewDetail').hidden,true);
 await read();assert.match($('sqlReviewDocument').textContent,/<actual>/);assert.equal($('sqlReviewApprove').disabled,true);
 $('sqlReviewConfirm').checked=true;fire('sqlReviewConfirm','change');assert.equal($('sqlReviewApprove').disabled,false);
 const n=calls.length;$('sqlReviewVersion').value='';fire('sqlReviewVersion','change');await fire('sqlReviewApprove');assert.equal(calls.length,n);
 $('sqlReviewVersion').value='pv';fire('sqlReviewVersion','change');await read();
 $('sqlReviewConfirm').checked=true;fire('sqlReviewConfirm','change');
 replies.push({profile_id:'prof',profile_version_id:'pv',version_number:1,profile_sha256:digest,status:'approved',active_version_id:'pv',enabled:false});await fire('sqlReviewApprove');
 assert.equal(calls.at(-1).url,'/v1/requirement-import-profiles/prof/versions/pv/approve-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{profile_sha256:digest});
 assert.match($('sqlReviewStatus').textContent,/已核准/);assert.equal($('sqlReviewApprove').disabled,true);
 const n2=calls.length;await fire('sqlReviewApprove');assert.equal(calls.length,n2);
 const approved={...version,status:'approved'};await load({...p,active_version_id:'pv'},approved);await read({...approved,profile:document});assert.equal($('sqlReviewConfirm').disabled,true);
 assert.equal($('sqlReviewEnableConfirm').disabled,false);assert.equal($('sqlReviewEnable').disabled,true);
 const beforeEnable=calls.length;await fire('sqlReviewEnable');assert.equal(calls.length,beforeEnable);
 $('sqlReviewEnableConfirm').checked=true;fire('sqlReviewEnableConfirm','change');assert.equal($('sqlReviewEnable').disabled,false);
 replies.push({...approved,active_version_id:'pv',enabled:true});await fire('sqlReviewEnable');
 assert.equal(calls.at(-1).url,'/v1/requirement-import-profiles/prof/versions/pv/enable-reviewed');
 assert.deepEqual(JSON.parse(calls.at(-1).options.body),{profile_sha256:digest});
 assert.match($('sqlReviewStatus').textContent,/已啟用 Profile/);assert.equal($('sqlReviewEnable').disabled,true);
 const afterEnable=calls.length;await fire('sqlReviewEnable');assert.equal(calls.length,afterEnable);
 await load({...p,active_version_id:'pv'},approved);await read({...approved,profile:document});
 $('sqlReviewEnableConfirm').checked=true;fire('sqlReviewEnableConfirm','change');
 replies.push(Promise.reject(new Error('lost enable response')));await fire('sqlReviewEnable');assert.match($('sqlReviewStatus').textContent,/無法確認啟用/);
 const lostEnable=calls.length;await fire('sqlReviewEnable');assert.equal(calls.length,lostEnable);
 await load({...p,active_version_id:'other'},approved);await read({...approved,profile:document});assert.equal($('sqlReviewEnable').disabled,true);
 await load({...p,enabled:true,active_version_id:'pv'},approved);await read({...approved,profile:document});assert.equal($('sqlReviewEnable').disabled,true);
 await load();await read();assert.equal($('sqlReviewEnableConfirm').disabled,true);$('sqlReviewConfirm').checked=true;fire('sqlReviewConfirm','change');
 replies.push(Promise.reject(new Error('lost response')));await fire('sqlReviewApprove');assert.match($('sqlReviewStatus').textContent,/無法確認/);
 const n3=calls.length;await fire('sqlReviewApprove');assert.equal(calls.length,n3);
 await load({...p,enabled:true});await read();assert.equal($('sqlReviewApprove').disabled,true);
 await load();let resolve;replies.push(new Promise(r=>resolve=r));const pending=fire('sqlReviewRead');$('authToken').value='test-b';fire('authToken','input');resolve(review);await pending;assert.equal($('sqlReviewDetail').hidden,true);assert.equal($('sqlReviewApprove').disabled,true);
 events.pagehide();assert.equal($('sqlReviewProfile').children.length,1);
 console.log('Reviewed SQL Profile approval simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
