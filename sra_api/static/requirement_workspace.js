/* Navigation and read-only saved SQL requirement browser. */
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
  let generation=0, sources=[], items=[], offset=0, loadedToken='';
  function clearDetails() {
    items=[];offset=0;
    $('sourceBrowserDetails').hidden=true;$('sourceBrowserDetails').replaceChildren();
    $('sourceBrowserItems').hidden=true;$('sourceBrowserRows').replaceChildren();
    $('sourceBrowserPage').textContent='';
    $('sourceBrowserPrev').disabled=true;$('sourceBrowserNext').disabled=true;
  }
  function filter() {
    generation++;clearDetails();
    const select=$('sourceBrowserSelect'); select.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='請選擇來源';select.appendChild(empty);
    const rows=sources.filter(x=>$('sourceBrowserAll').checked||x.enabled===true);
    for(const x of rows){
      const option=document.createElement('option');option.value=x.source_id;
      option.textContent=showText(x.name)+(x.enabled===true?'（啟用）':x.enabled===false?'（停用）':'（狀態未知）');
      select.appendChild(option);
    }
    select.value='';$('sourceBrowserRead').disabled=true;
    note('顯示 '+rows.length+' / '+sources.length+' 筆 SQL 來源；啟用狀態不代表正在排程使用。');
  }
  function reset() {
    generation++;sources=[];loadedToken='';$('sourceBrowserAll').checked=false;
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
    reset();const t=token(),g=generation;
    if(!t){note('請先登入 SRAF。');return;}
    note('讀取來源清單中…');
    try {
      const data=await get('/v1/requirement-sources',t);
      if(!current(g,t))return;
      sources=validList(data,'source_id').filter(x=>x.source_type==='sql_query');
      loadedToken=t;filter();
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
      const article=document.createElement('article'),title=document.createElement('strong'),meta=document.createElement('p'),body=document.createElement('p');
      title.textContent=showText(item.title);
      meta.textContent='要項編號：'+showText(item.external_item_id)+' ｜ 更新：'+showText(item.source_updated_at)+' ｜ 期限：'+showText(item.expires_at);
      body.textContent=showText(item.prompt_content);article.append(title,meta,body);target.appendChild(article);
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
      if(!source||source.source_id!==id||source.source_type!=='sql_query'||!safeId(source.import_profile_id))throw Error('invalid_source');
      const profile=await get('/v1/requirement-import-profiles/'+encodeURIComponent(source.import_profile_id),t);
      if(!matches())return;
      if(!profile||profile.profile_id!==source.import_profile_id)throw Error('invalid_profile');
      const sets=validList(await get('/v1/requirement-sets',t),'requirement_set_id').filter(x=>x.source_id===id);
      if(!matches())return;
      if(sets.length>1)throw Error('ambiguous_set');
      const fields=[['來源',source.name],['狀態',source.enabled===true?'啟用':source.enabled===false?'停用':'未知'],['資料對應規則',profile.name],['來源 ID',id],['建立時間',source.created_at]];
      if(!sets.length||!sets[0].active_snapshot_id){
        details(fields);note('尚未有已匯入的快照。請至「新增及設定來源」完成首次匯入。此處未查詢上游 SQL。');return;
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
      render();note('已讀取保存的快照，共 '+items.length+' 筆；不代表目前上游 SQL 即時內容。');
    }catch(_){if(matches()){clearDetails();note('無法確認來源或快照資料，請重新讀取。');}}
  }
  $('sourceBrowserLoad').addEventListener('click',load);
  $('sourceBrowserAll').addEventListener('change',filter);
  $('sourceBrowserSelect').addEventListener('change',()=>{generation++;clearDetails();$('sourceBrowserRead').disabled=!safeId($('sourceBrowserSelect').value);});
  $('sourceBrowserRead').addEventListener('click',read);
  $('sourceBrowserPrev').addEventListener('click',()=>{if(offset>=20){offset-=20;render();}});
  $('sourceBrowserNext').addEventListener('click',()=>{if(offset+20<items.length){offset+=20;render();}});
  $('authToken').addEventListener('input',reset);
  window.addEventListener('pagehide',reset);
})();
