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
  function canStartFirstImport(source) {
    return loadedToken && token() === loadedToken && source?.enabled === true &&
      source.source_type === 'sql_query' && source.source_mode === 'authoritative_snapshot' &&
      !packages.some(set => set.source_id === source.source_id);
  }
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
    $('sourceBrowserSchedules').disabled=!selected;
    const firstImport = $('sourceBrowserFirstImport');
    firstImport.hidden = firstImport.disabled = !canStartFirstImport(selected);
  }
  function filter() {
    generation++;clearDetails();
    const select=$('sourceBrowserSelect'); select.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='請選擇來源';select.appendChild(empty);
    const kind=$('sourceBrowserType').value, snapshot=$('sourceBrowserSnapshot').value;
    const rows=sources.filter(x=>($('sourceBrowserAll').checked||x.enabled===true)&&(!kind||kind===x.source_type));
    const sqlCount=sources.filter(x=>x.source_type==='sql_query').length;
    const setup=$('sourceBrowserSetupShortcut');
    setup.hidden=setup.disabled=!(loadedToken && token()===loadedToken && !sqlCount && (!kind||kind==='sql_query'));
    let visible = 0;
    for(const x of rows){
      const set=packages.find(s=>s.source_id===x.source_id);
      const hasSnapshot = safeId(set?.active_snapshot_id);
      if ((snapshot === 'saved' && !hasSnapshot) || (snapshot === 'missing' && hasSnapshot)) continue;
      visible++;
      const option=document.createElement('option');option.value=x.source_id;
      option.textContent=showText(set?.name||x.name)+' ｜ '+sourceType(x.source_type)+' ｜ '+
        (x.enabled===true?'啟用':x.enabled===false?'停用':'狀態未知')+
        (hasSnapshot?'':' ｜ 無有效快照');
      select.appendChild(option);
    }
    select.value='';selectionControls();
    if(!loadedToken)return;
    if(!visible)empty.textContent='尚無符合條件的來源';
    const summary='顯示 '+visible+' / '+sources.length+' 筆來源／要項包（SQL '+sqlCount+' 筆）。';
    if(!visible && !sources.length)note(summary+' 目前清單沒有已註冊來源；請先新增及設定來源。');
    else if(!visible && kind==='sql_query' && !sqlCount)note(summary+' 目前清單沒有已註冊 SQL 來源；SQL 資料表存在不代表已註冊。請先新增及設定來源。');
    else if(!visible)note(summary+' 請調整來源類型、匯入狀態或顯示停用及狀態未知的來源。');
    else note(summary+' 啟用狀態與快照可用性依清單讀取時的資料顯示。');
  }
  function reset() {
    generation++;sources=[];packages=[];loadedToken='';$('sourceBrowserAll').checked=false;$('sourceBrowserType').value='';
    $('sourceBrowserSnapshot').value='';
    filter();note('請讀取來源清單。');
  }
  async function get(path,t) {
    const res=await fetch(path,{method:'GET',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'});
    if(!res.ok){const error=Error('request_failed');error.status=res.status;throw error;}return res.json();
  }
  const current=(g,t)=>g===generation&&t===token();
  function validList(value,key) {
    if(!value||!Array.isArray(value.items)||value.items.some(x=>!x||!safeId(x[key]))||
       new Set(value.items.map(x=>x[key])).size!==value.items.length)throw Error('invalid_list');
    return value.items;
  }
  async function load() {
    const all=$('sourceBrowserAll').checked,kind=$('sourceBrowserType').value,snapshot=$('sourceBrowserSnapshot').value;
    reset();$('sourceBrowserAll').checked=all;$('sourceBrowserType').value=kind;
    $('sourceBrowserSnapshot').value=snapshot;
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
    }catch(error){if(current(g,t))note(error.status===401?'登入已失效，請重新登入。':error.status===403?'目前帳號無權讀取來源或要項集合。':'無法讀取來源清單，尚不能確認有無 SQL 來源。');}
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
      const setList=validList(await get('/v1/requirement-sets',t),'requirement_set_id');
      if(!matches())return;
      packages = setList;
      sources = sources.map(item => item.source_id === id ? source : item);
      selectionControls();
      const sets=packages.filter(x=>x.source_id===id);
      if(sets.length>1)throw Error('ambiguous_set');
      const fields=[['來源',source.name],['來源類型',sourceType(source.source_type)],['狀態',source.enabled===true?'啟用':source.enabled===false?'停用':'未知'],['資料對應規則',profile.name],['來源 ID',id],['建立時間',source.created_at]];
      if(!sets.length||!sets[0].active_snapshot_id){
        details(fields);note('此來源目前沒有可查看的有效快照。');return;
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
  async function findSchedule(setId, t, enabledOnly) {
    const path = '/v1/requirement-schedules?limit=1&offset=0&requirement_set_id=' + encodeURIComponent(setId);
    const result = await get(path + (enabledOnly ? '&enabled=true' : ''), t);
    const [schedule] = validList(result, 'schedule_id');
    if (result.limit !== 1 || result.offset !== 0 || result.items.length > 1 ||
        (schedule && (schedule.requirement_set_id !== setId || typeof schedule.enabled !== 'boolean' ||
          (enabledOnly && !schedule.enabled)))) throw Error('invalid_schedule');
    return schedule;
  }
  async function readScheduleLink() {
    const source = selectedSource(), t = token();
    if (!source || !t || t !== loadedToken) return;
    const g = ++generation;
    const matches = () => current(g, t) && selectedSource()?.source_id === source.source_id;
    clearDetails();
    note('查詢關聯排程中…');
    try {
      const sets = validList(await get('/v1/requirement-sets', t), 'requirement_set_id');
      if (!matches()) return;
      if (sets.some(set => !safeId(set.source_id))) throw Error('invalid_set');
      const linked = sets.filter(set => set.source_id === source.source_id);
      if (linked.length > 1) throw Error('ambiguous_set');
      if (!linked.length) {
        note('此來源尚無要項集合。');
        return;
      }
      const set = linked[0];
      let schedule = await findSchedule(set.requirement_set_id, t, true);
      if (!matches()) return;
      if (!schedule) schedule = await findSchedule(set.requirement_set_id, t, false);
      if (!matches()) return;
      const fields = [['來源', source.name], ['要項集合', set.name], ['要項集合 ID', set.requirement_set_id]];
      if (schedule) {
        fields.push(['排程', schedule.name], ['排程 ID', schedule.schedule_id],
          ['排程狀態', schedule.enabled ? '啟用' : '停用']);
      }
      details(fields);
      note(schedule ? '已顯示一筆關聯排程。' : '本次查無關聯排程。');
    } catch (_) {
      if (matches()) note('無法確認此來源的排程關聯，請重新查詢。');
    }
  }
  $('sourceBrowserLoad').addEventListener('click',load);
  $('sourceBrowserSetupShortcut').addEventListener('click',()=>{
    if(loadedToken && token()===loadedToken && !$('sourceBrowserSetupShortcut').disabled)show('Setup');
  });
  for (const id of ['sourceBrowserAll', 'sourceBrowserType', 'sourceBrowserSnapshot']) {
    $(id).addEventListener('change', () => { if (loadedToken) filter(); });
  }
  $('sourceBrowserSelect').addEventListener('change',()=>{
    generation++;clearDetails();selectionControls();
  });
  $('sourceBrowserFirstImport').addEventListener('click', () => {
    const source = selectedSource();
    if (!canStartFirstImport(source)) return;
    show('Setup');
    const input = $('sqlSourceId');
    input.value = source.source_id;
    input.dispatchEvent(new Event('input'));
    input.focus();
  });
  $('sourceBrowserRead').addEventListener('click',read);
  $('sourceBrowserLive').addEventListener('click',readLive);
  $('sourceBrowserSchedules').addEventListener('click',readScheduleLink);
  $('sourceBrowserPrev').addEventListener('click',()=>{if(offset>=20){offset-=20;render();}});
  $('sourceBrowserNext').addEventListener('click',()=>{if(offset+20<items.length){offset+=20;render();}});
  $('authToken').addEventListener('input',reset);
  window.addEventListener('pagehide',reset);
})();
