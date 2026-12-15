'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '..', 'sra_api', 'static', 'requirement_sql_setup.js'), 'utf8');
const ids = ['authToken','sqlSourceId','sqlPreviewBtn','sqlClearBtn','sqlSetupMessage',
  'sqlSetupResult','sqlSetupSummary','sqlSetupRows','sqlConfirm','sqlCommitBtn','sqlCommitResult'];
function node() {return {value:'', checked:false, disabled:false, hidden:true, textContent:'',
  children:[], handlers:{}, addEventListener(k,f){this.handlers[k]=f;},
  appendChild(n){this.children.push(n);}, replaceChildren(){this.children=[];}};}
const nodes = Object.fromEntries(ids.map(id=>[id,node()]));
const calls=[], replies=[], events={};
vm.runInNewContext(script, {document:{getElementById:id=>nodes[id],createElement:node},
  window:{addEventListener:(k,f)=>events[k]=f},encodeURIComponent,
  fetch: async (url,options)=>{calls.push({url,options});
    assert.equal(options.credentials,'omit'); assert.equal(options.cache,'no-store');
    assert.equal(options.redirect,'error'); assert.ok(replies.length);
    const reply=await replies.shift(); return {ok:typeof reply.status !== 'number',status:typeof reply.status === 'number' ? reply.status : 200,json:async()=>reply};
  }});
const fire=(id,event='click')=>nodes[id].handlers[event]();
const source={source_id:'src',name:'<script>SQL</script>',source_type:'sql_query',source_mode:'authoritative_snapshot',enabled:true};
const reviewed={source_id:'src',profile_version_id:'pv',profile_sha256:'a'.repeat(64),source_config_sha256:'b'.repeat(64),
 source_sha256:'c'.repeat(64),row_count:1,accepted_count:1,rejected_count:0,has_errors:false,
 classifications:[{external_item_id:'<script>ITEM</script>',classification:'new'}]};
async function preview(result=reviewed){replies.push(source,result); await fire('sqlPreviewBtn');}
(async()=>{
 assert.equal(calls.length,0); await fire('sqlPreviewBtn'); assert.equal(calls.length,0);
 nodes.authToken.value='TOKEN-A'; fire('authToken','input'); nodes.sqlSourceId.value='src';
 await preview();
 assert.equal(calls[0].url,'/v1/requirement-sources/src'); assert.equal(calls[0].options.method,'GET');
 assert.equal(calls[1].url,'/v1/requirement-sources/src/preview'); assert.equal(calls[1].options.method,'POST');
 assert.equal(calls[1].options.body,undefined);
 assert.equal(nodes.sqlSetupRows.children[0].children[0].textContent,'<script>ITEM</script>');
 assert.equal(nodes.sqlCommitBtn.disabled,true);
 await fire('sqlCommitBtn'); assert.equal(calls.length,2);
 nodes.sqlConfirm.checked=true; fire('sqlConfirm','change');
 replies.push({status:'committed',snapshot_id:'snap',import_run_id:'run',accepted_count:1,rejected_count:0});
 await fire('sqlCommitBtn');
 assert.equal(calls[2].url,'/v1/requirement-sources/src/first-sql-import');
 assert.deepEqual(JSON.parse(calls[2].options.body),{profile_version_id:'pv',profile_sha256:'a'.repeat(64),
 source_sha256:'c'.repeat(64),source_config_sha256:'b'.repeat(64)});
 assert.equal(nodes.sqlCommitResult.hidden,false); await fire('sqlCommitBtn'); assert.equal(calls.length,3);
 await preview({...reviewed,row_count:0,accepted_count:0,classifications:[]});
 assert.equal(nodes.sqlConfirm.disabled,true);
 await preview({...reviewed,classifications:[{external_item_id:'x',classification:'unchanged'}]});
 assert.equal(nodes.sqlCommitBtn.disabled,true);
 await preview(); nodes.sqlConfirm.checked=true; fire('sqlConfirm','change');
 replies.push({status:409}); await fire('sqlCommitBtn');
 assert.equal(nodes.sqlCommitBtn.disabled,true); assert.equal(nodes.sqlCommitResult.hidden,true);
 const before=calls.length; await fire('sqlCommitBtn'); assert.equal(calls.length,before);
 let resolve; replies.push(new Promise(r=>resolve=r)); const pending=fire('sqlPreviewBtn');
 nodes.authToken.value='TOKEN-B'; fire('authToken','input'); resolve(source); await pending;
 assert.equal(calls.length,before+1); assert.equal(nodes.sqlSetupResult.hidden,true);
 assert.equal(nodes.sqlSourceId.value,''); assert.equal(nodes.sqlCommitBtn.disabled,true);
 events.pagehide(); assert.equal(nodes.sqlSetupResult.hidden,true);
 console.log('SQL setup simulated browser PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
