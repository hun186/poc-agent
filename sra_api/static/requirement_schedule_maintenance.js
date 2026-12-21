/* Separate reviewed disable/rename; no batch cancellation or retry. */
(function(){
 'use strict';
 const $=id=>document.getElementById(id),base='/v1/requirement-schedules';
 const idOK=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,64}$/.test(x);
 const token=()=>$('authToken').value.trim(),name=()=>$('scheduleMaintainName').value.trim(),status=x=>{$('scheduleMaintainMessage').textContent=x;};
 let generation=0,busy=false,review=null;
 function selected(){try{if($('scheduleDetails').hidden)return null;const x=JSON.parse($('scheduleMetadata').textContent);return idOK(x.schedule_id)&&idOK(x.requirement_set_id)?{id:x.schedule_id,set:x.requirement_set_id}:null;}catch(_){return null;}}
 const same=(a,b)=>a&&b&&a.id===b.id&&a.set===b.set;
 const current=(g,t)=>g===generation&&t===token();
 const ready=()=>!busy&&review&&review.token===token()&&same(review.selection,selected());
 const renameOK=()=>ready()&&review.row.enabled===false&&name().length>0&&name().length<=240&&name()!==review.row.name;
 function controls(){
  $('scheduleMaintainRead').disabled=busy;
  $('scheduleMaintainName').disabled=!ready()||review.row.enabled!==false;
  $('scheduleMaintainConfirm').disabled=!ready()||!(review.row.enabled===true||renameOK());
  $('scheduleMaintainDisable').disabled=!ready()||review.row.enabled!==true||!$('scheduleMaintainConfirm').checked;
  $('scheduleMaintainRename').disabled=!renameOK()||!$('scheduleMaintainConfirm').checked;
 }
 function clear(){review=null;$('scheduleMaintainConfirm').checked=false;$('scheduleMaintainName').value='';$('scheduleMaintainDetail').textContent='';controls();}
 function reset(){generation++;clear();status('選擇或驗證已變更，請重新讀取。');}
 async function request(url,t,body){const o={method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'};
  if(body!==undefined){o.headers['Content-Type']='application/json';o.body=JSON.stringify(body);}const r=await fetch(url,o);if(!r.ok)throw Error('http_'+r.status);return r.json();}
 async function read(){if(busy)return;clear();const q=selected(),t=token(),g=++generation;
  if(!q||!t){status('請先選擇排程。');return;}busy=true;controls();
  try{const x=await request(base+'/'+encodeURIComponent(q.id),t);
   if(!current(g,t)||!same(q,selected()))return;
   if(!x||x.schedule_id!==q.id||x.requirement_set_id!==q.set||typeof x.name!=='string'||!x.name||x.name.length>240||
      typeof x.enabled!=='boolean'||!(x.active_version_id===null||idOK(x.active_version_id))||(x.enabled===false&&x.next_run_at!==null))throw Error('state');
   review={token:t,selection:q,row:x};$('scheduleMaintainDetail').textContent=JSON.stringify({schedule_id:q.id,requirement_set_id:q.set,name:x.name,enabled:x.enabled,active_version_id:x.active_version_id,next_run_at:x.next_run_at},null,2);
   status(x.name+'｜'+(x.enabled?'已讀取啟用排程；停用不會取消既有批次。':'已讀取停用排程；可更名。'));
  }catch(_){if(current(g,t)){clear();status('無法確認排程狀態。');}}finally{busy=false;controls();}
 }
 async function mutate(rename){
  if(!ready()||!$('scheduleMaintainConfirm').checked||(rename?!renameOK():review.row.enabled!==true))return;
  const x=review,t=x.token,g=++generation,body={requirement_set_id:x.selection.set,expected_name:x.row.name,expected_active_version_id:x.row.active_version_id};
  if(rename)body.new_name=name();busy=true;clear();controls();status('送出操作，請勿重送。');
  try{const r=await request(base+'/'+encodeURIComponent(x.selection.id)+(rename?'/rename-reviewed':'/disable-reviewed'),t,body);
   if(!current(g,t))return;
   if(!r||r.schedule_id!==x.selection.id||r.requirement_set_id!==x.selection.set||r.name!==(rename?body.new_name:body.expected_name)||
      r.active_version_id!==body.expected_active_version_id||r.enabled!==false||r.next_run_at!==null)throw Error('result');
   const saved=await request(base+'/'+encodeURIComponent(x.selection.id),t);
   if(!current(g,t))return;
   for(const key of ['schedule_id','requirement_set_id','name','active_version_id','enabled','next_run_at']){
    if(saved[key]!==r[key])throw Error('changed');
   }
   const message=rename?'已更名並核對。':'已停用未來自動排程；既有批次未取消。';
   status(message);
   window.dispatchEvent(new CustomEvent('sraf-maintained',{detail:message}));
  }catch(_){if(current(g,t))status('無法確認操作結果；請重新讀取，不自動重送。');}finally{busy=false;controls();}
 }
 for(const id of ['scheduleLoad','schedulePrev','scheduleNext','scheduleRows'])$(id).addEventListener('click',reset);
 $('scheduleFilterEnabled').addEventListener('change',reset);$('scheduleFilterSet').addEventListener('input',reset);
 $('authToken').addEventListener('input',reset);window.addEventListener('pagehide',reset);
 $('scheduleMaintainRead').addEventListener('click',read);
 $('scheduleMaintainName').addEventListener('input',()=>{$('scheduleMaintainConfirm').checked=false;controls();});
 $('scheduleMaintainConfirm').addEventListener('change',controls);
 $('scheduleMaintainDisable').addEventListener('click',()=>mutate(false));$('scheduleMaintainRename').addEventListener('click',()=>mutate(true));controls();
})();
