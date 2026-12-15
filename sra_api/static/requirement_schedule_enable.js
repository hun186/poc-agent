/* Explicit reviewed enablement of a disabled standalone SQL schedule. */
(function(){
 'use strict';
 const $=id=>document.getElementById(id),base='/v1/requirement-schedules';
 const safeId=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,64}$/.test(x),sha=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x),ref=x=>typeof x==='string'&&/^[A-Za-z0-9_.-]{1,128}$/.test(x);
 const token=()=>$('authToken').value.trim(),status=x=>{$('scheduleEnableMessage').textContent=x;};
 let generation=0,busy=false,review=null;
 function selection(){try{if($('scheduleDetails').hidden)return null;const s=JSON.parse($('scheduleMetadata').textContent),v=$('scheduleVersion').value;
  return safeId(s.schedule_id)&&safeId(s.requirement_set_id)&&safeId(v)?{id:s.schedule_id,set:s.requirement_set_id,v}:null;}catch(_){return null;}}
 const same=(a,b)=>a&&b&&a.id===b.id&&a.set===b.set&&a.v===b.v;
 const current=(g,t)=>g===generation&&t===token(),eligible=()=>!busy&&review&&review.token===token()&&same(review.selection,selection());
 function controls(){$('scheduleEnableRead').disabled=busy;$('scheduleEnableConfirm').disabled=!eligible();$('scheduleEnableCommit').disabled=!eligible()||!$('scheduleEnableConfirm').checked;}
 function clear(){review=null;$('scheduleEnableConfirm').checked=false;$('scheduleEnableDetail').textContent='';controls();}
 function reset(){generation++;clear();status('選擇或驗證已變更，請重新審閱。');}
 async function request(url,t,body){const opts={method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'};
  if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}const r=await fetch(url,opts);if(!r.ok){
   if(r.status===409){let code;try{code=(await r.json())?.detail?.code;}catch(_){}
    if(['schedule_refresh_not_configured','schedule_refresh_config_invalid','schedule_refresh_worker_unverified'].includes(code))throw new Error(code);}
   throw new Error('http_'+r.status);
  }return r.json();}
 async function read(){
  if(busy)return;clear();const q=selection(),t=token(),g=++generation;
  if(!q||!t){status('請先讀取排程並選擇已核准 Active Version。');return;}
  busy=true;controls();
  try{
   const x=await request(base+'/'+encodeURIComponent(q.id)+'/enable-review',t);
   if(!current(g,t)||!same(q,selection()))return;
   if(!x||x.schedule_id!==q.id||x.requirement_set_id!==q.set||x.schedule_version_id!==q.v||x.enabled!==false||x.api_refresh_configured!==true||x.local_worker_refresh_observed!==true||
      !safeId(x.source_id)||!safeId(x.snapshot_id)||!safeId(x.profile_id)||!safeId(x.profile_version_id)||
      !sha(x.profile_sha256)||!sha(x.config_sha256)||!sha(x.review_sha256)||
      !x.source_config||Object.keys(x.source_config).length!==2||!ref(x.source_config.connection_ref)||!ref(x.source_config.query_ref)||
      typeof x.timezone!=='string'||typeof x.model!=='string'||!x.recurrence||typeof x.recurrence!=='object'||Array.isArray(x.recurrence)||
      !['all_active','new_or_changed','changed_only'].includes(x.run_policy))throw new Error('review');
   review={token:t,selection:q,digest:x.review_sha256};
   $('scheduleEnableDetail').textContent=JSON.stringify({schedule_id:x.schedule_id,name:x.name,requirement_set_id:x.requirement_set_id,
      schedule_version_id:x.schedule_version_id,config_sha256:x.config_sha256,timezone:x.timezone,recurrence:x.recurrence,run_policy:x.run_policy,model:x.model,
      source_id:x.source_id,snapshot_id:x.snapshot_id,source_config:x.source_config,profile_id:x.profile_id,profile_version_id:x.profile_version_id,
      profile_sha256:x.profile_sha256,review_sha256:x.review_sha256,api_refresh_configured:true,local_worker_refresh_observed:true},null,2);
   status('API 更新模式與本機受管理 Worker 的啟動模式已核對；仍須確認所有 Worker 一致且資料來源正確。');
  }catch(e){if(current(g,t)){clear();status(['schedule_refresh_not_configured','schedule_refresh_config_invalid'].includes(e.message)?'API 尚未設定 SQL 自動更新模式，禁止啟用。請由管理者確認所有 Worker 設定。':e.message==='schedule_refresh_worker_unverified'?'無法確認本機 Schedule Worker 已使用 SQL 更新模式；禁止啟用。請查核啟動狀態。':'無法確認啟用資格，請核對 Profile、來源、快照及 Active Version。');}}finally{busy=false;controls();}
 }
 async function enable(){
  if(!eligible()||!$('scheduleEnableConfirm').checked)return;const x=review,t=x.token,g=++generation;
  busy=true;clear();controls();status('送出啟用；請勿重送。');
  try{
   const r=await request(base+'/'+encodeURIComponent(x.selection.id)+'/enable-reviewed',t,{review_sha256:x.digest});
   if(!current(g,t))return;
   if(!r||r.schedule_id!==x.selection.id||r.schedule_version_id!==x.selection.v||r.review_sha256!==x.digest||r.enabled!==true||typeof r.next_run_at!=='string'||!Number.isFinite(Date.parse(r.next_run_at)))throw new Error('result');
   status('已啟用排程；伺服器下次執行時間：'+r.next_run_at+'。請重新讀取確認。');
  }catch(e){if(current(g,t))status(['schedule_refresh_not_configured','schedule_refresh_config_invalid','schedule_refresh_worker_unverified'].includes(e.message)?'更新模式閘門未通過；請核對 API／Worker 並重新讀取排程。':'無法確認啟用結果；請重新讀取排程，不自動重送。');}finally{busy=false;controls();}
 }
 for(const id of ['scheduleLoad','schedulePrev','scheduleNext','scheduleRows'])$(id).addEventListener('click',reset);
 $('scheduleVersion').addEventListener('change',reset);$('scheduleFilterEnabled').addEventListener('change',reset);
 $('scheduleFilterSet').addEventListener('input',reset);$('authToken').addEventListener('input',reset);window.addEventListener('pagehide',reset);
 $('scheduleEnableRead').addEventListener('click',read);$('scheduleEnableConfirm').addEventListener('change',controls);$('scheduleEnableCommit').addEventListener('click',enable);controls();
})();
