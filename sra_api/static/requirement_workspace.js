/* Read-only saved requirement package table (SQL and file sources). */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const groups = ['Sources','Setup','Schedules','Runs','Advanced'];
  function show(group) {
    for (const name of groups) {
      $('workspace'+name+'Panel').hidden = name !== group;
      $('workspace'+name).setAttribute('aria-pressed', String(name === group));
    }
  }
  for (const name of groups) $('workspace'+name).addEventListener('click', () => show(name));
  const safeId = v => typeof v === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(v);
  const token = () => $('authToken').value.trim();
  const note = s => { $('sourceBrowserStatus').textContent = s; };
  const showText = v => String(v ?? '—');
  const sourceType = v => ({sql_query:'SQL',manual_upload:'檔案上傳',file_path:'伺服器檔案'})[v] || '其他';
  let generation=0, sources=[], packages=[], items=[], offset=0, loadedToken='';
  function clearDetails() {
    items=[];offset=0;$('sourceBrowserItemsTitle').textContent='已保存的要項內容';
    $('sourceBrowserDetails').hidden=true;$('sourceBrowserDetails').replaceChildren();
    $('sourceBrowserItems').hidden=true;$('sourceBrowserRows').replaceChildren();
    $('sourceBrowserPage').textContent='';
    $('sourceBrowserPrev').disabled=true;$('sourceBrowserNext').disabled=true;
  }
  function selectedSource() {
    return sources.find(x=>x.source_id===$('sourceBrowserSelect').value);
  }
  function selectionControls() {
    const selected=selectedSource();
    $('sourceBrowserRead').disabled=!selected;
    $('sourceBrowserLive').disabled=!selected||selected.source_type!=='sql_query'||selected.enabled!==true;
  }
  function filter() {
    generation++;clearDetails();
    const select=$('sourceBrowserSelect'); select.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='請選擇來源';select.appendChild(empty);
    const kind=$('sourceBrowserType').value;
    const rows=sources.filter(x=>($('sourceBrowserAll').checked||x.enabled===true)&&(!kind||kind===x.source_type));
    for(const x of rows){
      const option=document.createElement('option');option.value=x.source_id;
      const set=packages.find(s=>s.source_id===x.source_id);
      option.textContent=showText(set?.name||x.name)+' ｜ '+sourceType(x.source_type)+' ｜ '+
        (x.enabled===true?'啟用':x.enabled===false?'停用':'狀態未知')+
        (set?.active_snapshot_id?'':' ｜ 尚無快照');
      select.appendChild(option);
    }
    select.value='';selectionControls();
    note('顯示 '+rows.length+' / '+sources.length+' 筆來源／要項包；啟用狀態不代表正在排程使用。');
  }
  function reset() {
    generation++;sources=[];packages=[];loadedToken='';$('sourceBrowserAll').checked=false;$('sourceBrowserType').value='';
    filter();note('請讀取來源清單。');
  }
  async function get(path,t) {
    const res=await fetch(path,{method:'GET',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'});
    if(!res.ok)throw Error('request_failed');return res.json();
  }
  const current=(g,t)=>g===generation&&t===token();
  function validList(value,key) {
    if(!value||!Array.isArray(value.items)||value.items.some(x=>!x||!safeId(x[key]))||
       new Set(value.items.map(x=>x[key])).size!==value.items.length)throw Error('invalid_list');
    return value.items;
  }
  async function load() {
    const all=$('sourceBrowserAll').checked,kind=$('sourceBrowserType').value;
    reset();$('sourceBrowserAll').checked=all;$('sourceBrowserType').value=kind;
    const t=token(),g=generation;
    if(!t){note('請先登入 SRAF。');return;}
    note('讀取來源清單中…');
    try {
      const data=await get('/v1/requirement-sources',t);
      if(!current(g,t))return;
      const sourceList=validList(data,'source_id');
      const setList=validList(await get('/v1/requirement-sets',t),'requirement_set_id');
      if(!current(g,t))return;
      sources=sourceList;packages=setList;loadedToken=t;filter();
    }catch(_){if(current(g,t))note('無法讀取來源清單。');}
  }
  function details(fields) {
    const target=$('sourceBrowserDetails');target.replaceChildren();
    for(const [key,value] of fields){
      const dt=document.createElement('dt'),dd=document.createElement('dd');
      dt.textContent=key;dd.textContent=showText(value);target.append(dt,dd);
    }
    target.hidden=false;
  }
  function render() {
    const target=$('sourceBrowserRows');target.replaceChildren();
    for(const item of items.slice(offset,offset+20)){
      const tr=document.createElement('tr');
      for(const value of [item.external_item_id,item.title,item.prompt_content,item.source_updated_at,item.expires_at]){
        const td=document.createElement('td');td.textContent=showText(value);tr.appendChild(td);
      }
      target.appendChild(tr);
    }
    $('sourceBrowserPage').textContent=items.length?String(offset+1)+'–'+Math.min(offset+20,items.length)+' / '+items.length:'0 筆';
    $('sourceBrowserPrev').disabled=offset===0;$('sourceBrowserNext').disabled=offset+20>=items.length;
    $('sourceBrowserItems').hidden=false;
  }
  async function read() {
    const id=$('sourceBrowserSelect').value,t=token(),g=++generation;
    clearDetails();
    if(!safeId(id)||!t||t!==loadedToken||!sources.some(x=>x.source_id===id))return;
    const matches=()=>current(g,t)&&$('sourceBrowserSelect').value===id;
    note('讀取已保存的資料…');
    try{
      const source=await get('/v1/requirement-sources/'+encodeURIComponent(id),t);
      if(!matches())return;
      if(!source||source.source_id!==id||source.source_type!==sources.find(x=>x.source_id===id).source_type||!safeId(source.import_profile_id))throw Error('invalid_source');
      const profile=await get('/v1/requirement-import-profiles/'+encodeURIComponent(source.import_profile_id),t);
      if(!matches())return;
      if(!profile||profile.profile_id!==source.import_profile_id)throw Error('invalid_profile');
      const sets=validList(await get('/v1/requirement-sets',t),'requirement_set_id').filter(x=>x.source_id===id);
      if(!matches())return;
      if(sets.length>1)throw Error('ambiguous_set');
      const fields=[['來源',source.name],['來源類型',sourceType(source.source_type)],['狀態',source.enabled===true?'啟用':source.enabled===false?'停用':'未知'],['資料對應規則',profile.name],['來源 ID',id],['建立時間',source.created_at]];
      if(!sets.length||!sets[0].active_snapshot_id){
        details(fields);note('尚未有已匯入的快照。請先完成該來源的首次匯入。此處未讀取原始來源。');return;
      }
      const set=sets[0],sid=set.active_snapshot_id;
      if(!safeId(sid))throw Error('invalid_snapshot');
      const prefix='/v1/requirement-snapshots/'+encodeURIComponent(sid);
      const snapshot=await get(prefix,t);
      if(!matches())return;
      if(!snapshot||snapshot.snapshot_id!==sid||snapshot.requirement_set_id!==set.requirement_set_id)throw Error('invalid_snapshot');
      const data=await get(prefix+'/items',t);
      if(!matches())return;
      if(!data||!Array.isArray(data.items)||data.items.some(x=>!x||x.snapshot_id!==sid||typeof x.title!=='string'||typeof x.prompt_content!=='string'))throw Error('invalid_items');
      items=data.items;details([...fields,['要項集合',set.name],['快照時間',snapshot.activated_at],['快照 ID',sid]]);
      render();note('已讀取保存的快照，共 '+items.length+' 筆；不代表目前原始來源的即時內容。');
    }catch(_){if(matches()){clearDetails();note('無法確認來源或快照資料，請重新讀取。');}}
  }
  async function readLive() {
    const id=$('sourceBrowserSelect').value,t=token(),g=++generation,selected=selectedSource();
    clearDetails();
    if(!safeId(id)||!t||t!==loadedToken||!selected||selected.source_type!=='sql_query'||selected.enabled!==true)return;
    const matches=()=>current(g,t)&&$('sourceBrowserSelect').value===id;
    note('讀取目前 SQL 資料…');
    try {
      const result=await get('/v1/requirement-sources/'+encodeURIComponent(id)+'/live-preview',t);
      if(!matches())return;
      const count=x=>Number.isSafeInteger(x)&&x>=0;
      if(!result||result.source_id!==id||!safeId(result.profile_version_id)||
          !Array.isArray(result.items)||result.items.length>100||
          !count(result.row_count)||!count(result.accepted_count)||!count(result.diagnostic_count)||
          result.accepted_count>result.row_count||result.returned_count!==result.items.length||
          result.accepted_count<result.returned_count||result.truncated!==(result.accepted_count>result.returned_count)||
          typeof result.has_errors!=='boolean'||typeof result.observed_at!=='string'||
          result.items.some(x=>!x||typeof x.external_item_id!=='string'||typeof x.title!=='string'||typeof x.prompt_content!=='string'))throw Error('invalid_preview');
      items=result.items;
      details([['來源',selected.name],['讀取時間',result.observed_at],['資料筆數',result.row_count],
        ['正規化成功',result.accepted_count],['診斷數',result.diagnostic_count],['有錯誤',result.has_errors?'是':'否'],
        ['預覽筆數',result.returned_count]]);
      $('sourceBrowserItemsTitle').textContent='即時 SQL 預覽（未匯入）';
      render();
      note('即時 SQL 讀取完成；未匯入或修改快照。'+(result.truncated?'僅顯示受筆數及容量限制的前段資料。':'')+
        (result.has_errors?'資料有錯誤，請先確認欄位及來源。':''));
    }catch(_){if(matches()){clearDetails();note('無法讀取即時 SQL，請確認來源、資料對應及連線。未修改快照。');}}
  }
  $('sourceBrowserLoad').addEventListener('click',load);
  $('sourceBrowserAll').addEventListener('change',filter);
  $('sourceBrowserType').addEventListener('change',filter);
  $('sourceBrowserSelect').addEventListener('change',()=>{generation++;clearDetails();selectionControls();});
  $('sourceBrowserRead').addEventListener('click',read);
  $('sourceBrowserLive').addEventListener('click',readLive);
  $('sourceBrowserPrev').addEventListener('click',()=>{if(offset>=20){offset-=20;render();}});
  $('sourceBrowserNext').addEventListener('click',()=>{if(offset+20<items.length){offset+=20;render();}});
  $('authToken').addEventListener('input',reset);
  window.addEventListener('pagehide',reset);
})();
