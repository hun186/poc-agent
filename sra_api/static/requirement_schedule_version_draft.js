/* Explicit disabled-schedule recurrence drafts; no activation or execution. */
(function(){
 'use strict';
 const $=id=>document.getElementById(id), base='/v1/requirement-schedules', LIMIT=20;
 const safeId=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,64}$/.test(x), sha=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
 const token=()=>$('authToken').value.trim(), val=id=>$(id).value.trim(), status=x=>{$('svDraftMessage').textContent=x;};
 const dayIds=Array.from({length:7},(_,i)=>'svDraftDay'+(i+1));
 const fields=['svDraftTimezone','svDraftKind','svDraftTime','svDraftMonthDay','svDraftEvery','svDraftUnit','svDraftAnchor','svDraftPolicy','svDraftModel',...dayIds];
 let generation=0,busy=false,auth=null,rows=[],offset=0,basis=null;
 const current=(g,t)=>g===generation&&t===token(), ready=()=>!busy&&auth!==null&&auth===token();
 const selected=()=>rows.find(x=>x.schedule_id===val('svDraftSchedule'));
 function positiveInt(s,max){return /^[0-9]+$/.test(s)&&Number.isSafeInteger(Number(s))&&Number(s)>=1&&Number(s)<=max?Number(s):null;}
 function config(){
  if(!basis||!selected()||basis.schedule_id!==selected().schedule_id)return null;
  const timezone=val('svDraftTimezone'),model=val('svDraftModel'),run_policy=val('svDraftPolicy'),kind=val('svDraftKind');
  if(!timezone||timezone.length>128||!model||model.length>240||!['all_active','new_or_changed','changed_only'].includes(run_policy))return null;
  let recurrence;
  if(kind==='interval'){
   const every=positiveInt(val('svDraftEvery'),10080),unit=val('svDraftUnit'),anchor_at=val('svDraftAnchor');
   if(!every||!['minutes','hours','days'].includes(unit)||!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}$/.test(anchor_at)||!Number.isFinite(Date.parse(anchor_at)))return null;
   recurrence={kind,every,unit,anchor_at};
  }else{
   let local_time=val('svDraftTime');
   if(!/^([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?$/.test(local_time))return null;
   if(local_time.length===5)local_time+=':00';
   recurrence={kind,local_time};
   if(kind==='weekly'){const weekdays=dayIds.flatMap((id,i)=>$(id).checked?[i+1]:[]);if(!weekdays.length)return null;recurrence.weekdays=weekdays;}
   else if(kind==='monthly'){const day=positiveInt(val('svDraftMonthDay'),31);if(!day)return null;recurrence.day=day;recurrence.invalid_day='last_day';}
   else if(kind!=='daily')return null;
  }
  return {timezone,recurrence,run_policy,model,requirement_set_id:basis.requirement_set_id,
    expected_active_version_id:basis.active_version_id,latest_version_number:basis.latest_version_number};
 }
 function controls(){
  $('svDraftLoad').disabled=busy;$('svDraftPrev').disabled=!ready()||offset===0;$('svDraftNext').disabled=!ready()||rows.length!==LIMIT;
  $('svDraftSchedule').disabled=!ready();$('svDraftRead').disabled=!ready()||!selected();
  for(const id of fields)$(id).disabled=!ready()||!basis;
  const kind=val('svDraftKind');$('svDraftLocal').hidden=kind==='interval';$('svDraftWeekly').hidden=kind!=='weekly';$('svDraftMonthly').hidden=kind!=='monthly';$('svDraftInterval').hidden=kind!=='interval';
  const body=config();$('svDraftPreview').textContent=body?JSON.stringify(body,null,2):'';
  $('svDraftConfirm').disabled=!ready()||!body;$('svDraftCreate').disabled=!ready()||!body||!$('svDraftConfirm').checked;
 }
 function clearBasis(){basis=null;$('svDraftBasis').textContent='';$('svDraftConfirm').checked=false;}
 function clear(){auth=null;rows=[];offset=0;clearBasis();const sel=$('svDraftSchedule');sel.replaceChildren();const option=document.createElement('option');option.value='';option.textContent='請選擇';sel.appendChild(option);sel.value='';$('svDraftPage').textContent='第 1 頁';controls();}
 function reset(){generation++;clear();$('svDraftModel').value='';$('svDraftAnchor').value='';controls();status('驗證已變更，請重新讀取；已送出操作不會因此取消。');}
 async function request(url,t,body){const opts={method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'};if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}const r=await fetch(url,opts);if(!r.ok)throw new Error('http_'+r.status);return r.json();}
 async function load(next=0){
  if(busy)return;clear();const t=token(),g=++generation;if(!t){status('請輸入 Token。');return;}busy=true;controls();
  try{const r=await request(base+'?enabled=false&limit=20&offset='+next,t);if(!current(g,t))return;
   if(!r||r.limit!==LIMIT||r.offset!==next||!Array.isArray(r.items)||r.items.length>LIMIT||r.items.some(x=>!x||!safeId(x.schedule_id)||!safeId(x.requirement_set_id)||x.enabled!==false)||new Set(r.items.map(x=>x.schedule_id)).size!==r.items.length)throw new Error('list');
   rows=r.items;offset=next;auth=t;for(const x of rows){const option=document.createElement('option');option.value=x.schedule_id;option.textContent=String(x.name??'')+' / '+x.schedule_id;$('svDraftSchedule').appendChild(option);}
   $('svDraftPage').textContent='第 '+(offset/LIMIT+1)+' 頁';status('請選擇停用排程並核對。');
  }catch(_){if(current(g,t)){clear();status('無法讀取停用排程。');}}finally{busy=false;controls();}
 }
 async function read(){
  if(!ready()||!selected())return;const row=selected(),t=auth,g=++generation;clearBasis();busy=true;controls();
  try{const x=await request(base+'/'+encodeURIComponent(row.schedule_id),t);if(!current(g,t)||!selected()||selected().schedule_id!==row.schedule_id)return;
   if(!x||x.schedule_id!==row.schedule_id||x.requirement_set_id!==row.requirement_set_id||x.enabled!==false||!(x.active_version_id===null||safeId(x.active_version_id))||!Array.isArray(x.versions)||x.versions.some(v=>!v||!safeId(v.schedule_version_id)||!Number.isSafeInteger(v.version_number)||v.version_number<1||!sha(v.config_sha256))||new Set(x.versions.map(v=>v.version_number)).size!==x.versions.length||new Set(x.versions.map(v=>v.schedule_version_id)).size!==x.versions.length||(x.active_version_id!==null&&!x.versions.some(v=>v.schedule_version_id===x.active_version_id)))throw new Error('detail');
   const latest_version_number=x.versions.reduce((m,v)=>Math.max(m,v.version_number),0);
   basis={schedule_id:x.schedule_id,name:x.name,requirement_set_id:x.requirement_set_id,active_version_id:x.active_version_id,latest_version_number};
   $('svDraftBasis').textContent=JSON.stringify(basis,null,2);status('已核對排程，請設定週期與模型。');
  }catch(_){if(current(g,t)){clearBasis();status('無法核對停用排程。');}}finally{busy=false;controls();}
 }
 async function create(){
  const body=config();if(!ready()||!body||!$('svDraftConfirm').checked)return;
  const t=auth,g=++generation,id=basis.schedule_id;busy=true;clear();controls();status('送出版本草稿，請勿重送。');
  try{const x=await request(base+'/'+encodeURIComponent(id)+'/versions/drafts',t,body);if(!current(g,t))return;
   if(!x||x.schedule_id!==id||!safeId(x.schedule_version_id)||!sha(x.config_sha256)||x.version_number!==body.latest_version_number+1||x.status!=='draft')throw new Error('result');
   status('已建立版本草稿 '+x.schedule_version_id+'；請重新讀取實際版本確認，未核准或啟用。');
  }catch(_){if(current(g,t))status('無法確認版本建立結果；請先重新讀取版本清單，不自動重送。');}finally{busy=false;controls();}
 }
 $('svDraftLoad').addEventListener('click',()=>load());
 $('svDraftPrev').addEventListener('click',()=>{if(ready()&&offset>0)return load(offset-LIMIT);});
 $('svDraftNext').addEventListener('click',()=>{if(ready()&&rows.length===LIMIT)return load(offset+LIMIT);});
 $('svDraftSchedule').addEventListener('change',()=>{generation++;clearBasis();controls();});
 $('svDraftRead').addEventListener('click',read);
 for(const id of fields)for(const event of ['input','change'])$(id).addEventListener(event,()=>{$('svDraftConfirm').checked=false;controls();});
 $('svDraftConfirm').addEventListener('change',controls);$('svDraftCreate').addEventListener('click',create);
 $('authToken').addEventListener('input',reset);window.addEventListener('pagehide',reset);controls();
})();
