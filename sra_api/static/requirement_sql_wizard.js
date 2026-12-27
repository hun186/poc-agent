/* Guided SQL source setup: reuse reviewed routes, one explicitly confirmed mutation per step. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const template = {
  "format": "sql_rows",
  "source_timezone": "Asia/Taipei",
  "source_mode": "authoritative_snapshot",
  "mapping": {
    "external_item_id": {
      "source": "ITEMNO",
      "required": true,
      "transforms": [
        "trim",
        "to_text"
      ]
    },
    "title": {
      "source": "TITLE",
      "required": true,
      "transforms": [
        "trim",
        "normalize_whitespace"
      ]
    },
    "prompt_content": {
      "source": "CONTENT",
      "aliases": [
        "CONTENT "
      ],
      "required": true,
      "transforms": [
        "trim"
      ]
    },
    "source_updated_at": {
      "source": "UPDT",
      "required": true,
      "type": "datetime",
      "transforms": [
        "to_datetime"
      ]
    },
    "expires_at": {
      "source": "DeadlineDT",
      "required": false,
      "type": "datetime",
      "transforms": [
        "empty_to_null",
        "to_datetime"
      ]
    },
    "source_created_by": {
      "source": "CreateApeno",
      "required": false,
      "type": "int",
      "transforms": [
        "empty_to_null",
        "to_int"
      ]
    },
    "source_updated_by": {
      "source": "UpdateApeno",
      "required": false,
      "type": "int",
      "transforms": [
        "empty_to_null",
        "to_int"
      ]
    },
    "source_created_at": {
      "source": "CrtDT",
      "required": true,
      "type": "datetime",
      "transforms": [
        "to_datetime"
      ]
    }
  }
};
  const canonical = {...template, worksheet:null, mapping:Object.fromEntries(
    Object.entries(template.mapping).map(([key,field])=>[key,{aliases:[],required:false,type:'text',match:'normalized',transforms:[],default:null,...field}]))};
  const labels={external_item_id:'要項編號',title:'標題',prompt_content:'要項內容',source_updated_at:'更新時間',expires_at:'截止時間',source_created_by:'建立人',source_updated_by:'更新人',source_created_at:'建立時間'};
  const profiles='/v1/requirement-import-profiles',sources='/v1/requirement-sources',sets='/v1/requirement-sets';
  const inputs=['sqlWizardName','sqlWizardProfile','sqlWizardConnection','sqlWizardQuery'];
  const idOK=v=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,64}$/.test(v);
  const shaOK=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
  const refOK=v=>typeof v==='string'&&/^[A-Za-z0-9_.-]{1,128}$/.test(v);
  const countOK=v=>Number.isSafeInteger(v)&&v>=0;
  const token=()=>$('authToken').value.trim();
  const text=(id,value)=>{$(id).textContent=value;};
  const config=()=>{const [name,profile,connection,query]=inputs.map(id=>$(id).value.trim());return {name,profile,connection,query};};
  const sorted=v=>Array.isArray(v)?v.map(sorted):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,sorted(v[k])])):v;
  const equal=(a,b)=>JSON.stringify(sorted(a))===JSON.stringify(sorted(b));
  const path=(base,id)=>base+'/'+encodeURIComponent(id);
  let generation=0,busy=false,plan=null,completed=null,profileRead=0;
  const fail=message=>{throw new Error(message);};
  const valid=c=>c.name&&c.name.length<=240&&(!c.profile||idOK(c.profile))&&(!c.connection||refOK(c.connection))&&(!c.query||refOK(c.query));
  const current=ctx=>ctx.g===generation&&ctx.t===token()&&equal(ctx.c,config());
  function controls(){
    $('sqlWizardInspect').disabled=busy||!token()||!valid(config());
    $('sqlWizardNext').disabled=busy||!plan||!current(plan.ctx)||(plan.mutation&&!$('sqlWizardConfirm').checked);
    $('sqlWizardAction').hidden=!plan&&!busy;
    $('sqlWizardConfirmLabel').hidden=!plan?.mutation;
    $('sqlWizardConfirm').disabled=busy;
    $('sqlWizardAction').setAttribute('aria-busy',String(busy));
    text('sqlWizardNext',plan?.label||'下一步');
    for(const id of inputs)$(id).disabled=busy;
  }
  function stage(active, done=false) {
    for(let step=1;step<=4;step++){
      const indicator=$('sqlWizardStep'+step);
      indicator.setAttribute('aria-current',step===active?'step':'false');
      indicator.dataset.state=step<active||done?'complete':step===active?'current':'pending';
    }
  }
  function clear(){
    plan=null;completed=null;$('sqlWizardDone').hidden=true;
    $('sqlWizardPreview').hidden=true;$('sqlWizardRows').replaceChildren();
    $('sqlWizardMapping').hidden=true;$('sqlWizardMappingRows').replaceChildren();text('sqlWizardDetails','');
    $('sqlWizardMapping').open=false; $('sqlWizardConfirm').checked=false;
    text('sqlWizardProgress',''); stage(0);
  }
  function reset(){generation++;clear();text('sqlWizardResult','');text('sqlWizardStatus','設定已變更，請查核設定進度。已送出的操作不會因此取消。');controls();}
  async function request(ctx,url,method='GET',body){
    if(!current(ctx))fail('stale');
    const opts={method,headers:{Authorization:'Bearer '+ctx.t},credentials:'omit',cache:'no-store',redirect:'error'};
    if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
    const response=await (window.SrafSession?.request ?? fetch)(url,opts);
    if(!current(ctx))fail('stale');
    if(!response.ok){
      if(response.status===503 && window.SrafSession?.responseError)
        throw await window.SrafSession.responseError(response);
      fail(response.status===403?'permission':response.status===401?'login':'request');
    }
    const data=await response.json();
    if(!current(ctx))fail('stale');
    return data;
  }
  function list(data,key){
    if(!data||!Array.isArray(data.items)||data.items.some(x=>!x||!idOK(x[key]))||
       new Set(data.items.map(x=>x[key])).size!==data.items.length)fail('invalid');
    return data.items;
  }
  function unique(rows,key,value){
    const found=rows.filter(x=>x[key]===value);
    if(found.length>1)fail('duplicate');
    return found[0]||null;
  }
  function row(target,values){
    const tr=document.createElement('tr');for(const value of values){const td=document.createElement('td');td.textContent=String(value??'—');tr.appendChild(td);}$(target).appendChild(tr);
  }
  function mapping(document,details){
    $('sqlWizardMappingRows').replaceChildren();
    for(const [key,field] of Object.entries(document.mapping))row('sqlWizardMappingRows',[labels[key],field.source,field.required?'是':'否',field.type]);
    text('sqlWizardMappingTitle',details?'已保存的資料欄位對應':'待建立的標準資料欄位對應');
    text('sqlWizardDetails',JSON.stringify(details??document,null,2));$('sqlWizardMapping').hidden=false;
  }
  function next(ctx,label,message,action,progress){
    plan={ctx,label,action,mutation:label!=='讀取並預覽 SQL'};
    $('sqlWizardConfirm').checked=false;
    text('sqlWizardConfirmText','我已審閱這一步，並確認「'+label+'」。');
    stage(Number(progress[0]));
    text('sqlWizardStatus',message);
    text('sqlWizardProgress',progress+'｜'+label);
    controls();
  }
  function confirmedMapping(review,v,p){
    if(!review||review.profile_id!==p.profile_id||review.profile_version_id!==v.profile_version_id||
       review.profile_sha256!==v.profile_sha256||review.version_number!==v.version_number||
       review.status!==v.status||!shaOK(review.profile_sha256)||!equal(review.profile,canonical))fail('mapping');
    mapping(review.profile,review);
  }
  async function inspect(ctx,expected={}){
    clear();text('sqlWizardStatus','讀取實際設定進度…');
    const c=ctx.c;
    // Resolve an existing source before offering any Profile creation.
    const found=unique(list(await request(ctx,sources),'source_id'),'name',c.name);
    if(expected.source&&found?.source_id!==expected.source)fail('identity');
    const sid=found?.source_id;
    const sp=sid?path(sources,sid):null;
    const source=sp?await request(ctx,sp):null;
    const config={
      connection_ref:c.connection||(found?source?.source_config?.connection_ref:'requirement_upstream'),
      query_ref:c.query||(found?source?.source_config?.query_ref:'requirement_upstream_all')
    };
    if(found&&(!source||source.source_id!==sid||source.name!==c.name||
      source.source_type!=='sql_query'||source.source_mode!=='authoritative_snapshot'||
      !idOK(source.import_profile_id)||!refOK(config.connection_ref)||!refOK(config.query_ref)||
      !equal(source.source_config,config)||typeof source.enabled!=='boolean'))fail('identity');

    const available=list(await request(ctx,profiles),'profile_id');
    const selected=source?.import_profile_id||c.profile;
    if(source&&c.profile&&source.import_profile_id!==c.profile)fail('identity');
    const defaultName=c.name+' 資料對應';
    const p=selected?available.find(row=>row.profile_id===selected):unique(available,'name',defaultName);
    if((selected&&!p)||(expected.profile&&p?.profile_id!==expected.profile))fail('identity');
    if(!p){
      if(defaultName.length>240)fail('profile_name');
      mapping(canonical);
      return next(ctx,'建立資料對應','尚未建立資料對應「'+defaultName+'」。',async()=>{
        const observed=list(await request(ctx,profiles),'profile_id');
        if(unique(observed,'name',defaultName))fail('identity');
        const r=await request(ctx,profiles,'POST',{name:defaultName,description:'',enabled:false});
        if(!idOK(r?.profile_id)||r.enabled!==false)fail('invalid');
        return {profile:r.profile_id};
      },'1 / 4　資料對應');
    }
    const pid=p.profile_id,pp=path(profiles,pid);
    const detail=await request(ctx,pp);
    if(detail.profile_id!==pid||typeof p.name!=='string'||detail.name!==p.name||typeof detail.enabled!=='boolean')fail('identity');
    text('sqlWizardProfileStatus','沿用「'+p.name+'」（'+(detail.enabled?'已啟用':'停用')+'）。');
    const versions=list({items:detail.versions},'profile_version_id');
    let version;
    if(detail.active_version_id===null&&detail.enabled===false){
      if(!versions.length){
        mapping(canonical);
        return next(ctx,'建立標準欄位對應','沿用「'+p.name+'」，尚未建立欄位規則。',async()=>{
          const r=await request(ctx,pp+'/versions','POST',{profile:template});
          if(r?.profile_id!==pid||!idOK(r.profile_version_id)||r.status!=='draft')fail('invalid');
          return {profile:pid,version:r.profile_version_id};
        },'1 / 4　資料對應');
      }
      if(versions.length!==1||versions[0].status!=='draft')fail('mapping');
      version=versions[0];
    }else if(idOK(detail.active_version_id)){
      version=versions.find(v=>v.profile_version_id===detail.active_version_id);
      if(!version||version.status!=='approved')fail('mapping');
    }else fail('mapping');
    if(!idOK(version.profile_version_id)||version.profile_id!==pid||version.format!=='sql_rows'||
       version.source_mode!=='authoritative_snapshot'||!shaOK(version.profile_sha256)||
       !Number.isSafeInteger(version.version_number)||version.version_number<1||
       (expected.version&&version.profile_version_id!==expected.version))fail('mapping');
    const vp=pp+'/versions/'+encodeURIComponent(version.profile_version_id);
    const review=await request(ctx,vp+(detail.enabled?'/active-mapping':'/review'));
    confirmedMapping(review,version,detail);
    const bound={profile:pid,version:version.profile_version_id};
    if(!detail.enabled){
      const approve=detail.active_version_id===null;
      const route=approve?'approve-reviewed':'enable-reviewed';
      return next(ctx,approve?'確認並核准欄位對應':'確認並啟用資料對應',
        approve?'實際保存的八欄規則符合標準；請確認核准。':'欄位規則已核准，尚未啟用。',async()=>{
        const r=await request(ctx,vp+'/'+route,'POST',{profile_sha256:review.profile_sha256});
        if(r?.profile_id!==pid||r.profile_version_id!==bound.version||r.profile_sha256!==review.profile_sha256||
           r.status!=='approved'||r.active_version_id!==bound.version||r.enabled!==!approve)fail('invalid');
        return bound;
      },'1 / 4　資料對應');
    }
    if(!found)return next(ctx,'建立 SQL 來源','資料對應已啟用。建立停用來源「'+c.name+'」。',async()=>{
      const observed=list(await request(ctx,sources),'source_id');
      if(unique(observed,'name',c.name))fail('identity');
      const r=await request(ctx,sources,'POST',{name:c.name,source_type:'sql_query',source_mode:'authoritative_snapshot',source_config:config,import_profile_id:pid,enabled:false});
      if(!idOK(r?.source_id)||r.enabled!==false||r.import_profile_id!==pid||r.source_type!=='sql_query')fail('invalid');
      return {...bound,source:r.source_id};
    },'2 / 4　SQL 來源');
    bound.source=sid;
    const set=unique(list(await request(ctx,sets),'requirement_set_id'),'source_id',sid);
    if(expected.snapshot&&!set)fail('existing_set');
    if(set){
      if(!source.enabled||!idOK(set.active_snapshot_id)||(expected.snapshot&&set.active_snapshot_id!==expected.snapshot))fail('existing_set');
      const snapshotPath=path('/v1/requirement-snapshots',set.active_snapshot_id);
      const snapshot=await request(ctx,snapshotPath);
      const saved=await request(ctx,snapshotPath+'/items');
      if(snapshot?.snapshot_id!==set.active_snapshot_id||snapshot.requirement_set_id!==set.requirement_set_id||
         (expected.importRun&&snapshot.import_run_id!==expected.importRun)||!Array.isArray(saved?.items)||
         (expected.itemCount!==undefined&&saved.items.length!==expected.itemCount)||
         saved.items.some(item=>item?.snapshot_id!==set.active_snapshot_id||
           typeof item.external_item_id!=='string'||typeof item.prompt_content!=='string'))fail('existing_set');
      completed={ctx,sourceId:sid,setId:set.requirement_set_id,snapshotId:set.active_snapshot_id};
      $('sqlWizardDone').hidden=false;
      stage(4,true);
      text('sqlWizardStatus',(expected.snapshot?'首次匯入完成。':'此來源已有有效快照，未重新匯入。')+
        ' 已回讀有效快照，共 '+saved.items.length+' 筆。');
      return;
    }
    if(!source.enabled){
      const r=await request(ctx,sp+'/enable-review');
      if(r.source_id!==sid||r.enabled!==false||r.import_profile_id!==pid||r.profile_version_id!==bound.version||
         r.profile_sha256!==review.profile_sha256||!shaOK(r.review_sha256)||r.source_type!=='sql_query'||
         r.source_mode!=='authoritative_snapshot'||!equal(r.source_config,config)||!equal(r.profile,canonical))fail('identity');
      return next(ctx,'確認並啟用 SQL 來源','伺服器已核對具名來源及資料對應；尚未讀取上游 SQL。',async()=>{
        const result=await request(ctx,sp+'/enable-reviewed','POST',{review_sha256:r.review_sha256});
        if(result?.source_id!==sid||result.enabled!==true||result.import_profile_id!==pid||
           result.profile_version_id!==bound.version||result.review_sha256!==r.review_sha256)fail('invalid');
        return bound;
      },'2 / 4　SQL 來源');
    }
    next(ctx,'讀取並預覽 SQL','SQL 來源已啟用，尚未匯入；下一步只讀取上游資料。',async()=>{
      const r=await request(ctx,sp+'/preview','POST');
      const view=r?.sql_content_preview;
      if(r?.source_id!==sid||r.profile_version_id!==bound.version||r.profile_sha256!==review.profile_sha256||
         !shaOK(r.source_sha256)||!shaOK(r.source_config_sha256)||!countOK(r.row_count)||!countOK(r.accepted_count)||
         !countOK(r.rejected_count)||typeof r.has_errors!=='boolean'||!Array.isArray(r.classifications)||
         !view||!Array.isArray(view.items)||!countOK(view.returned_count)||view.returned_count!==view.items.length||
         view.returned_count>100||typeof view.truncated!=='boolean'||
         view.items.some(item=>!item||typeof item.external_item_id!=='string'||typeof item.title!=='string'||typeof item.prompt_content!=='string'))fail('invalid');
      $('sqlWizardRows').replaceChildren();
      for(const item of view.items)row('sqlWizardRows',[item.external_item_id,item.title,item.prompt_content,item.source_updated_at,item.expires_at]);
      $('sqlWizardPreview').hidden=false;
      const summary='SQL 讀取 '+r.row_count+' 筆；正規化 '+r.accepted_count+' 筆；診斷 '+r.rejected_count+' 筆。';
      if(r.row_count===0||r.row_count!==r.accepted_count||r.rejected_count!==0||r.has_errors||
         r.classifications.length!==r.accepted_count||r.classifications.some(x=>x.classification!=='new')||
         view.truncated||view.returned_count!==r.accepted_count||
         new Set(view.items.map(x=>x.external_item_id)).size!==view.returned_count||
         !equal(view.items.map(x=>x.external_item_id).sort(),r.classifications.map(x=>x.external_item_id).sort())){
        text('sqlWizardStatus',summary+' 預覽不完整或有異常；不得直接匯入，請檢查來源或進階設定。');
        text('sqlWizardProgress','3 / 4　要項預覽');return null;
      }
      const body={profile_version_id:r.profile_version_id,profile_sha256:r.profile_sha256,source_sha256:r.source_sha256,source_config_sha256:r.source_config_sha256};
      next(ctx,'確認並匯入要項包',summary+' 請確認實際內容後匯入，不啟動排程。',async()=>{
        const result=await request(ctx,sp+'/first-sql-import','POST',body);
        if(result?.status!=='committed'||!idOK(result.snapshot_id)||!idOK(result.import_run_id)||
           result.accepted_count!==r.accepted_count||result.rejected_count!==0)fail('invalid');
        return {...bound,snapshot:result.snapshot_id,importRun:result.import_run_id,itemCount:result.accepted_count};
      },'3 / 4　要項預覽');
      return null;
    },'3 / 4　要項預覽');
  }
  const messages={profile_name:'自動產生的對應名稱過長，請縮短要項包名稱或選用既有資料對應。',permission:'目前帳號權限不足；核准與啟用須由 superuser 完成。',login:'登入已失效，請重新登入。',duplicate:'同名資料有多筆，請使用進階設定確認，不自動選取。',mapping:'既有資料對應不符合單一標準版本，請使用進階設定確認，不覆寫。',identity:'設定與實際來源不一致，請查核名稱、對應及具名參照。',existing_set:'已存在要項集合但狀態不完整，請使用進階設定查核。'};
  async function execute(action,ctx){
    busy=true;controls();
    try{await action();}
    catch(error){if(current(ctx)){clear();text('sqlWizardResult','');text('sqlWizardStatus',window.SrafSession?.requirementUnavailable?.(error) || (messages[error.message]||'操作未能確認完成。')+' 請重新查核設定進度；不自動重送。');}}
    finally{busy=false;controls();}
  }
  $('sqlWizardInspect').addEventListener('click',()=>{
    if(busy||!token()||!valid(config()))return;
    text('sqlWizardResult','');
    const ctx={t:token(),c:config(),g:++generation};
    return execute(()=>inspect(ctx),ctx);
  });
  $('sqlWizardConfirm').addEventListener('change',controls);
  $('sqlWizardNext').addEventListener('click',()=>{
    if(busy||!plan||!current(plan.ctx)||(plan.mutation&&!$('sqlWizardConfirm').checked))return;
    const {ctx,label,action}=plan;
    plan=null;
    $('sqlWizardConfirm').checked=false;
    text('sqlWizardResult','正在執行「'+label+'」…');
    return execute(async()=>{
      const expected=await action();
      if(expected&&current(ctx))await inspect(ctx,expected);
      if(current(ctx))text('sqlWizardResult','已完成「'+label+'」'+(expected?'並回讀設定進度。':'，請查看預覽結果。'));
    },ctx);
  });
  for(const id of inputs)$(id).addEventListener(id==='sqlWizardProfile'?'change':'input',reset);
  async function loadProfileChoices() {
    const select=$('sqlWizardProfile'), t=token(), run=++profileRead;
    const automatic=document.createElement('option');
    automatic.value='';automatic.textContent='依來源自動查找';
    select.replaceChildren(automatic);select.value='';
    text('sqlWizardProfileStatus',t?'讀取既有資料對應…':'登入後讀取既有資料對應。');
    if(!t)return;
    const active=()=>run===profileRead&&t===token();
    try {
      const res=await (window.SrafSession?.request ?? fetch)(profiles,{
        method:'GET',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'
      });
      if(!res.ok)fail('request');
      const rows=list(await res.json(),'profile_id');
      if(!active())return;
      for(const profile of rows){
        const option=document.createElement('option');
        option.value=profile.profile_id;
        option.textContent=String(profile.name??'未命名')+' ｜ '+(profile.enabled===true?'啟用':profile.enabled===false?'停用':'狀態未知');
        select.appendChild(option);
      }
      text('sqlWizardProfileStatus',rows.length?'可直接選取既有資料對應。':'目前沒有已註冊資料對應。');
    }catch(_){if(active())text('sqlWizardProfileStatus','無法讀取選項。查核進度時會重新確認伺服器資料。');}
  }
  $('sqlWizardOpenPackage').addEventListener('click',()=>{
    if(completed&&current(completed.ctx)){
      window.dispatchEvent(new CustomEvent('sraf-open-requirement-package',{detail:completed.sourceId}));
    }
  });
  $('sqlWizardOpenSchedules').addEventListener('click',()=>{
    if(completed&&current(completed.ctx)){
      const {sourceId,setId,snapshotId}=completed;
      $('workspaceSchedules').click();
      window.dispatchEvent(new CustomEvent('sraf-open-schedule-wizard',{detail:{sourceId,setId,snapshotId}}));
    }
  });
  $('authToken').addEventListener('input',()=>{
    $('sqlWizardName').value='';$('sqlWizardConnection').value='';
    $('sqlWizardQuery').value='';reset();loadProfileChoices();
  });
  window.addEventListener('pagehide',()=>{profileRead++;reset();});
  controls();
})();
