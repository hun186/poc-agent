/* Explicit creation of a disabled standalone SQL schedule; no execution. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const token = () => $('authToken').value.trim();
  const safeId = x => typeof x === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(x);
  const name = () => $('scheduleDraftName').value.trim();
  const status = x => { $('scheduleDraftMessage').textContent = x; };
  let generation = 0, busy = false, auth = null, choices = [];
  const selected = () => choices.find(x => x.requirement_set_id === $('scheduleDraftSet').value);
  const ready = () => !busy && auth !== null && auth === token();
  const eligible = () => ready() && selected() && name().length > 0 && name().length <= 240;
  const current = (g,t) => g === generation && t === token();
  function controls() {
    $('scheduleDraftLoad').disabled = busy;
    $('scheduleDraftConfirm').disabled = !eligible();
    $('scheduleDraftCreate').disabled = !eligible() || !$('scheduleDraftConfirm').checked;
  }
  function clear() {
    auth = null; choices = []; $('scheduleDraftConfirm').checked = false;
    $('scheduleDraftDetail').textContent = '';
    const s = $('scheduleDraftSet'); s.replaceChildren();
    const option = document.createElement('option'); option.value = ''; option.textContent = '請選擇';
    s.appendChild(option); s.value = ''; controls();
  }
  function reset() {
    generation++; clear(); $('scheduleDraftName').value = ''; controls();
    status('驗證已變更，請重新讀取；已送出的操作不會因此取消。');
  }
  async function request(url,t,body) {
    const opts = {method:body === undefined ? 'GET' : 'POST', headers:{Authorization:'Bearer '+t},
      credentials:'omit',cache:'no-store',redirect:'error'};
    if (body !== undefined) {opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
    const r=await fetch(url,opts); if(!r.ok) throw new Error('http_'+r.status); return r.json();
  }
  function list(x,key) {
    if(!x || !Array.isArray(x.items) || x.items.some(y=>!y||!safeId(y[key])) ||
       new Set(x.items.map(y=>y[key])).size!==x.items.length) throw new Error('invalid_list');
    return x.items;
  }
  async function load() {
    if(busy) return;
    clear(); const t=token(),g=++generation;
    if(!t){status('請輸入有權限的 Token。');return;}
    busy=true;controls();status('讀取中…');
    try {
      const sets=list(await request('/v1/requirement-sets',t),'requirement_set_id');
      if(!current(g,t))return;
      const sources=list(await request('/v1/requirement-sources',t),'source_id');
      if(!current(g,t))return;
      const sqlSources=new Map(sources.filter(x=>x.enabled===true&&x.source_type==='sql_query'&&x.source_mode==='authoritative_snapshot').map(x=>[x.source_id,x]));
      choices=sets.filter(x=>safeId(x.active_snapshot_id)&&sqlSources.has(x.source_id)).map(x=>({
        requirement_set_id:x.requirement_set_id,source_id:x.source_id,snapshot_id:x.active_snapshot_id,
        set_name:String(x.name??''),source_name:String(sqlSources.get(x.source_id).name??'')
      }));
      for(const x of choices){const option=document.createElement('option');option.value=x.requirement_set_id;
        option.textContent=x.set_name+' / '+x.requirement_set_id+' / '+x.source_name;$('scheduleDraftSet').appendChild(option);}
      auth=t;status('清單已讀取；後端將重新核對所選來源及快照。');
    }catch(_){if(current(g,t)){clear();status('無法讀取要項 Set。');}}
    finally{busy=false;controls();}
  }
  function changed() {
    $('scheduleDraftConfirm').checked=false;
    const x=selected();$('scheduleDraftDetail').textContent=x?JSON.stringify(x,null,2):'';
    controls();
  }
  async function create() {
    if(!eligible()||!$('scheduleDraftConfirm').checked)return;
    const x=selected(),t=auth,g=++generation,body={name:name(),requirement_set_id:x.requirement_set_id,source_id:x.source_id,snapshot_id:x.snapshot_id};
    busy=true;clear();controls();status('送出草稿建立，請勿重送。');
    try {
      const r=await request('/v1/requirement-schedules/drafts',t,body);
      if(!current(g,t))return;
      if(!r||!safeId(r.schedule_id)||r.requirement_set_id!==body.requirement_set_id||r.name!==body.name||
         r.enabled!==false||r.active_version_id!==null||r.next_run_at!==null)throw new Error('invalid_result');
      status('已建立停用草稿 '+r.schedule_id+'。請重新讀取下方排程清單；未建立版本或執行報告。');
    }catch(_){if(current(g,t))status('無法確認草稿建立結果；請先重新讀取排程清單，不自動重送。');}
    finally{busy=false;controls();}
  }
  $('scheduleDraftLoad').addEventListener('click',load);
  $('scheduleDraftSet').addEventListener('change',changed);
  $('scheduleDraftName').addEventListener('input',changed);
  $('scheduleDraftConfirm').addEventListener('change',controls);
  $('scheduleDraftCreate').addEventListener('click',create);
  $('authToken').addEventListener('input',reset);window.addEventListener('pagehide',reset);
  controls();
})();
