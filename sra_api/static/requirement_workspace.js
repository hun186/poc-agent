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
  const formatter = new Intl.DateTimeFormat('sv-SE', {
    timeZone:'Asia/Taipei', year:'numeric', month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
  });
  function localTime(value, missing='—') {
    if(value == null)return missing;
    const parsed=Date.parse(value);
    return Number.isFinite(parsed)?formatter.format(parsed)+' (UTC+08:00)':'時間無法辨識';
  }
  const sourceType = v => ({sql_query:'SQL',manual_upload:'檔案上傳',file_path:'伺服器檔案'})[v] || '其他';
  const origin = value => value==='production'||value==='test'?value:'unknown';
  const originText = value => ({production:'正式',test:'測試',unknown:'未知'})[origin(value)];
  const sourceState = row => row.enabled===true?'啟用':row.enabled===false?'停用':'狀態未知';
  let generation=0, sources=[], packages=[], items=[], offset=0, loadedToken='';
  function canStartFirstImport(source) {
    return loadedToken && token() === loadedToken && source?.enabled === true &&
      source.source_type === 'sql_query' && source.source_mode === 'authoritative_snapshot' &&
      !packages.some(set => set.source_id === source.source_id);
  }
  function clearDetails() {
    items=[];offset=0;$('sourceBrowserItemsTitle').textContent='已保存的要項內容';
    $('sourceBrowserDetails').hidden=true;$('sourceBrowserDetails').replaceChildren();
    $('sourceBrowserTechnical').hidden=true;$('sourceBrowserTechnical').open=false;
    $('sourceBrowserTechnicalFields').replaceChildren();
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
    const wizard = $('sourceBrowserScheduleWizard');
    wizard.hidden = wizard.disabled = !selected || selected.enabled !== true ||
      selected.source_type !== 'sql_query' || selected.source_mode !== 'authoritative_snapshot' ||
      !packages.some(set => set.source_id === selected.source_id && safeId(set.active_snapshot_id));
    const firstImport = $('sourceBrowserFirstImport');
    firstImport.hidden = firstImport.disabled = !canStartFirstImport(selected);
  }
  function filter(preferred='') {
    generation++;clearDetails();
    const select=$('sourceBrowserSelect'); select.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='請選擇來源';select.appendChild(empty);
    const kind=$('sourceBrowserType').value, snapshot=$('sourceBrowserSnapshot').value;
    const [scope,classification]=$('sourceBrowserOrigin').value.split(':');
    const showDisabled=$('sourceBrowserAll').checked;
    const inventory=$('sourceBrowserInventoryRows');
    inventory.replaceChildren();
    $('sourceBrowserInventory').hidden=true;
    const sqlCount=sources.filter(x=>x.source_type==='sql_query').length;
    const setup=$('sourceBrowserSetupShortcut');
    setup.hidden=setup.disabled=!(loadedToken && token()===loadedToken && !sqlCount && (!kind||kind==='sql_query'));
    const bySource=new Map();
    for(const pkg of packages)bySource.set(pkg.source_id,bySource.has(pkg.source_id)?null:pkg);
    let visible=0, selected='';
    for(const source of sources){
      const set=bySource.get(source.source_id);
      const ambiguous=bySource.has(source.source_id)&&!set;
      const saved=safeId(set?.active_snapshot_id);
      if((!showDisabled&&source.enabled!==true)||(kind&&kind!==source.source_type)||
        (snapshot==='saved'&&!saved)||(snapshot==='missing'&&(saved||ambiguous))||
        (scope==='source'&&origin(source.inventory_origin)!==classification)||
        (scope==='package'&&(!set||origin(set.inventory_origin)!==classification)))continue;
      const importState=ambiguous?'集合關聯需查核':saved?'已匯入':set?.active_snapshot_id?'快照狀態未知':'尚未匯入';
      const option=document.createElement('option');option.value=source.source_id;
      option.textContent=showText(set?.name||source.name)+' ｜ '+sourceType(source.source_type)+' ｜ '+
        sourceState(source)+' ｜ '+importState+' ｜ 來源'+originText(source.inventory_origin)+
        (set?'／要項包'+originText(set.inventory_origin):'');
      select.appendChild(option);
      const row=document.createElement('tr');
      for(const value of [source.name,sourceType(source.source_type),originText(source.inventory_origin),
        sourceState(source),set?.name,set?originText(set.inventory_origin):null,importState]){
        const cell=document.createElement('td');cell.textContent=showText(value);row.appendChild(cell);
      }
      inventory.appendChild(row);
      if(source.source_id===preferred)selected=preferred;
      visible++;
    }
    select.value=selected;selectionControls();
    if(!loadedToken)return;
    $('sourceBrowserInventory').hidden=!visible;
    if(!visible)empty.textContent='尚無符合條件的來源';
    const summary='顯示 '+visible+' / '+sources.length+' 筆來源／要項包（SQL '+sqlCount+' 筆）。';
    if(!sources.length)note(summary+' 目前清單沒有已註冊來源；請先新增及設定來源。');
    else if(kind==='sql_query'&&!sqlCount)note(summary+' 目前清單沒有已註冊 SQL 來源；請先新增及設定來源。');
    else if(!visible&&!showDisabled&&sources.every(source=>source.enabled===false))note(summary+' 目前來源皆已停用。可勾選顯示停用來源。');
    else if(!visible)note(summary+' 沒有來源符合目前的篩選條件。');
    else note(summary);
  }
  function reset() {
    generation++;sources=[];packages=[];loadedToken='';$('sourceBrowserAll').checked=false;$('sourceBrowserType').value='';
    $('sourceBrowserSnapshot').value='';$('sourceBrowserOrigin').value='';
    filter();note(token()?'尚未讀取來源清單。':'請先登入 SRAF。');
  }
  async function get(path,t) {
    const res=await (window.SrafSession?.request ?? fetch)(path,{method:'GET',headers:{Authorization:'Bearer '+t},credentials:'omit',cache:'no-store',redirect:'error'});
    if(!res.ok){
      if(window.SrafSession?.responseError) throw await window.SrafSession.responseError(res);
      const error=Error('request_failed');error.status=res.status;throw error;
    }return res.json();
  }
  const current=(g,t)=>g===generation&&t===token();
  function validList(value,key) {
    if(!value||!Array.isArray(value.items)||value.items.some(x=>!x||!safeId(x[key]))||
       new Set(value.items.map(x=>x[key])).size!==value.items.length)throw Error('invalid_list');
    return value.items;
  }
  async function load(preferred='') {
    sources=[];packages=[];loadedToken='';filter();
    const t=token(),g=generation;
    if(!t){note('請先登入 SRAF。');return;}
    note('讀取來源清單中…');
    try {
      const data=await get('/v1/requirement-sources',t);
      if(!current(g,t))return;
      const sourceList=validList(data,'source_id');
      const setList=validList(await get('/v1/requirement-sets',t),'requirement_set_id');
      if(!current(g,t))return;
      if(setList.some(set=>!safeId(set.source_id)))throw Error('invalid_set');
      sources=sourceList;packages=setList;loadedToken=t;filter(preferred);
    }catch(error){if(current(g,t))note(window.SrafSession?.requirementUnavailable?.(error) ||
      (error.status===401?'登入已失效，請重新登入。':error.status===403?'目前帳號無權讀取來源或要項集合。':
      error.status===503?'來源服務目前無法使用，請稍後重新讀取。':'無法讀取來源清單，請重新讀取。'));}
  }
  function details(fields,id='sourceBrowserDetails') {
    const target=$(id);target.replaceChildren();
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
      for(const value of [item.external_item_id,item.title]){
        const td=document.createElement('td');td.textContent=showText(value);tr.appendChild(td);
      }
      const content=document.createElement('td'), disclosure=document.createElement('details');
      const summary=document.createElement('summary'), full=document.createElement('div');
      const excerpt=Array.from(item.prompt_content.trim());
      summary.textContent=excerpt.slice(0,100).join('')+(excerpt.length>100?'…':'');
      full.textContent=item.prompt_content;
      full.className='requirement-content-text';
      disclosure.append(summary,full);content.appendChild(disclosure);tr.appendChild(content);
      for(const value of [localTime(item.source_updated_at),localTime(item.expires_at,'未設定')]){
        const td=document.createElement('td');td.className='requirement-timestamp';
        td.textContent=value;tr.appendChild(td);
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
      const fields=[['來源',source.name],['來源類型',sourceType(source.source_type)],['狀態',sourceState(source)],
        ['來源溯源',originText(source.inventory_origin)],['資料對應規則',profile.name]];
      const technical=[['來源 ID',id],['建立時間',localTime(source.created_at)]];
      $('sourceBrowserTechnical').hidden=false;
      details(technical,'sourceBrowserTechnicalFields');
      if(!sets.length||!sets[0].active_snapshot_id){
        details(fields);note('此來源尚未匯入要項，沒有可查看的有效快照。');return;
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
      items=data.items;details([...fields,['要項集合',set.name],['要項包溯源',originText(set.inventory_origin)],
        ['快照時間',localTime(snapshot.activated_at)]]);
      details([...technical,['快照 ID',sid]],'sourceBrowserTechnicalFields');
      render();note(items.length?'已讀取保存的快照，共 '+items.length+' 筆。':'有效快照已載入，目前沒有條目。');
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
  $('sourceBrowserLoad').addEventListener('click',()=>load());
  window.addEventListener('sraf-open-requirement-package',async event=>{
    if(!safeId(event.detail)||!token())return;
    show('Sources');
    $('sourceBrowserAll').checked=true;
    for(const id of ['sourceBrowserType','sourceBrowserSnapshot','sourceBrowserOrigin'])$(id).value='';
    await load(event.detail);
    if($('sourceBrowserSelect').value===event.detail)await read();
  });
  $('sourceBrowserSetupShortcut').addEventListener('click',()=>{
    if(loadedToken && token()===loadedToken && !$('sourceBrowserSetupShortcut').disabled)show('Setup');
  });
  for (const id of ['sourceBrowserAll', 'sourceBrowserType', 'sourceBrowserSnapshot', 'sourceBrowserOrigin']) {
    $(id).addEventListener('change', () => { if (loadedToken) filter(); });
  }
  $('sourceBrowserSelect').addEventListener('change',()=>{
    generation++;clearDetails();selectionControls();
  });
  $('sourceBrowserFirstImport').addEventListener('click', () => {
    const source = selectedSource();
    if (!canStartFirstImport(source)) return;
    show('Setup');
    $('sqlSetupAdvanced').open=true;
    const input = $('sqlSourceId');
    input.value = source.source_id;
    input.dispatchEvent(new Event('input'));
    input.focus();
  });
  $('sourceBrowserRead').addEventListener('click',read);
  $('sourceBrowserLive').addEventListener('click',readLive);
  $('sourceBrowserSchedules').addEventListener('click',readScheduleLink);
  $('sourceBrowserScheduleWizard').addEventListener('click', () => {
    const source = selectedSource();
    if (!source || $('sourceBrowserScheduleWizard').disabled) return;
    show('Schedules');
    window.dispatchEvent(new CustomEvent('sraf-open-schedule-wizard',{detail:{sourceId:source.source_id}}));
  });
  $('sourceBrowserPrev').addEventListener('click',()=>{if(offset>=20){offset-=20;render();}});
  $('sourceBrowserNext').addEventListener('click',()=>{if(offset+20<items.length){offset+=20;render();}});
  $('authToken').addEventListener('input',reset);
  window.addEventListener('pagehide',reset);
})();
