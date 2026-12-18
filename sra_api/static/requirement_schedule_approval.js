/* Independently reviewed draft approval, no schedule activation. */
(function(){
 'use strict';
 const $=id=>document.getElementById(id),base='/v1/requirement-schedules';
 const safeId=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,64}$/.test(x),sha=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
 const token=()=>$('authToken').value.trim(),status=x=>{$('scheduleApproveMessage').textContent=x;};
 let generation=0,busy=false,review=null;
 function selection(){
  try{
   if($('scheduleDetails').hidden)return null;
   const s=JSON.parse($('scheduleMetadata').textContent),v=$('scheduleVersion').value;
   return safeId(s.schedule_id)&&safeId(s.requirement_set_id)&&safeId(v)?{id:s.schedule_id,set:s.requirement_set_id,v}:null;
  }catch(_){return null;}
 }
 const same=(a,b)=>a&&b&&a.id===b.id&&a.set===b.set&&a.v===b.v;
 const current=(g,t)=>g===generation&&t===token();
 const eligible=()=>!busy&&review&&review.token===token()&&same(review.selection,selection());
 function controls(){
  $('scheduleApproveRead').disabled=busy;
  $('scheduleApproveConfirm').disabled=!eligible();
  $('scheduleApproveCommit').disabled=!eligible()||!$('scheduleApproveConfirm').checked;
 }
 function clear(){review=null;$('scheduleApproveConfirm').checked=false;$('scheduleApproveDetail').textContent='';controls();}
 function reset(){generation++;clear();status('選擇或驗證已變更；請重新審閱。');}
 async function request(url,t,body){
  const opts={method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'};
  if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
  const r=await fetch(url,opts);if(!r.ok)throw new Error('http_'+r.status);return r.json();
 }
 async function read(){
  if(busy)return;clear();const q=selection(),t=token(),g=++generation;
  if(!q||!t){status('請先讀取排程並選擇草稿版本。');return;}
  busy=true;controls();status('讀取實際核准基準…');
  try{
   const path=base+'/'+encodeURIComponent(q.id),s=await request(path,t);
   if(!current(g,t)||!same(q,selection()))return;
   if(!s||s.schedule_id!==q.id||s.requirement_set_id!==q.set||s.enabled!==false||s.next_run_at!==null||
     !(s.active_version_id===null||safeId(s.active_version_id))||!Array.isArray(s.versions))throw new Error('basis');
   const matches=s.versions.filter(v=>v&&v.schedule_version_id===q.v);
   if(matches.length!==1)throw new Error('version');const v=matches[0];
   if(v.status!=='draft'||!sha(v.config_sha256)||!Number.isSafeInteger(v.version_number)||v.version_number<1||s.active_version_id===q.v)throw new Error('draft');
   const x=await request(path+'/versions/'+encodeURIComponent(q.v),t);
   if(!current(g,t)||!same(q,selection()))return;
   if(!x||x.schedule_id!==q.id||x.schedule_version_id!==q.v||x.version_number!==v.version_number||x.status!=='draft'||x.config_sha256!==v.config_sha256||
     typeof x.timezone!=='string'||typeof x.model!=='string'||!x.recurrence||typeof x.recurrence!=='object'||Array.isArray(x.recurrence)||
     !['all_active','new_or_changed','changed_only'].includes(x.run_policy))throw new Error('changed');
   $('scheduleApproveDetail').textContent=JSON.stringify({schedule_id:q.id,name:s.name,requirement_set_id:q.set,enabled:false,expected_active_version_id:s.active_version_id,version:x},null,2);
   if(x.config_schema_version===2||x.activation_blocked_reason){
    status('此版本含共同前置指令，部署能力尚未核對，僅可保存草稿。');
    return;
   }
   review={token:t,selection:q,number:x.version_number,body:{config_sha256:x.config_sha256,expected_active_version_id:s.active_version_id}};
   status('已讀取實際草稿，確認後只核准此版本。');
  }catch(_){if(current(g,t)){clear();status('無法確認停用排程草稿資格，請重新讀取。');}}
  finally{busy=false;controls();}
 }
 async function approve(){
  if(!eligible()||!$('scheduleApproveConfirm').checked)return;
  const x=review,t=x.token,g=++generation;busy=true;clear();controls();status('送出核准；請勿重送。');
  try{
   const r=await request(base+'/'+encodeURIComponent(x.selection.id)+'/versions/'+encodeURIComponent(x.selection.v)+'/approve-reviewed',t,x.body);
   if(!current(g,t))return;
   if(!r||r.schedule_id!==x.selection.id||r.schedule_version_id!==x.selection.v||r.version_number!==x.number||r.config_sha256!==x.body.config_sha256||r.status!=='approved'||r.enabled!==false||r.next_run_at!==null)throw new Error('result');
   status('版本已核准，排程仍停用；請重新讀取排程及版本確認。');
  }catch(_){if(current(g,t))status('無法確認核准結果；請重新讀取，不自動重送。');}
  finally{busy=false;controls();}
 }
 for(const id of ['scheduleLoad','schedulePrev','scheduleNext','scheduleRows'])$(id).addEventListener('click',reset);
 $('scheduleVersion').addEventListener('change',reset);
 $('scheduleFilterEnabled').addEventListener('change',reset);$('scheduleFilterSet').addEventListener('input',reset);
 $('authToken').addEventListener('input',reset);window.addEventListener('pagehide',reset);
 $('scheduleApproveRead').addEventListener('click',read);$('scheduleApproveConfirm').addEventListener('change',controls);
 $('scheduleApproveCommit').addEventListener('click',approve);controls();
})();
