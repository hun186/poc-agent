'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const asset = name => fs.readFileSync(path.join(__dirname, '..', 'sra_api', 'static', name), 'utf8');

function harness({initial = '', hostname = 'sraf.test', protocol = 'https:', product = false} = {}) {
  const key = 'sra_editor_token';
  const nodes = new Map(), local = new Map([[key, initial]]), tab = new Map();
  const calls = [], responders = new Map();
  const storage = map => ({
    getItem: k => map.get(k), removeItem: k => map.delete(k), setItem: (k,v) => map.set(k,v)
  });
  const dom = () => Object.assign(new EventTarget(), {value:'', hidden:false, textContent:'', dataset:{}});
  function getElementById(id) {
    if (id === 'loadTasks' && !product) return null;
    if (!nodes.has(id)) {
      const n = dom();
      n.count = 0;
      n.click = () => { ++n.count; n.dispatchEvent(new Event('click')); };
      nodes.set(id,n);
    }
    return nodes.get(id);
  }
  const window = Object.assign(new EventTarget(), {
    location:{protocol,hostname,hash:''}, localStorage:storage(local), sessionStorage:storage(tab)
  });
  const ctx = vm.createContext({window,document:{getElementById},Event,CustomEvent,
    fetch:async (url, options) => {
      calls.push({url, options});
      assert.equal(options.credentials,'omit');
      assert.equal(options.cache,'no-store');
      assert.equal(options.redirect,'error');
      const next = responders.get(url);
      assert.ok(next, 'unexpected request ' + url);
      return next();
    }
  });
  const user = (username,role='data_reader') => ({user:{username,role}});
  function response(url, status, body) { responders.set(url, () => ({status,ok:status<400,json:async()=>body})); }
  function start() {
    vm.runInContext(asset('sraf_web_session.js'),ctx);
    vm.runInContext(asset('report_jobs_auth.js'),ctx);
  }
  function fire(name, fields={}) { window.dispatchEvent(Object.assign(new Event(name),fields)); }
  return {window,$:getElementById,local,tab,calls,responders,response,start,user,fire,key};
}
const drain = () => new Promise(resolve=>setImmediate(resolve));

(async()=>{
  const guest = harness();
  guest.start();
  assert.equal(guest.$('reportLoginLink').hidden,false);
  assert.equal(guest.calls.length,0);

  const report = harness({initial:'first'});
  report.response('/v1/auth/me',200,report.user('viewer'));
  report.start();await drain();
  assert.match(report.$('reportAuthUser').textContent,/viewer.*data_reader/);
  assert.equal(report.$('reportLoginLink').hidden,true);
  assert.equal(report.$('listJobsBtn').count,1);
  assert.equal(report.$('authToken').value,'first');
  assert.equal(report.$('authToken').dataset.role,'data_reader');
  report.response('/v1/report/jobs',403,{});
  await report.window.SrafSession.request('/v1/report/jobs',{headers:{Authorization:'Bearer first'}});
  assert.equal(report.$('authToken').value,'first','RBAC denial is distinct from expiration');
  report.response('/v1/report/jobs',401,{});
  await report.window.SrafSession.request('/v1/report/jobs',{headers:{Authorization:'Bearer first'}});
  assert.equal(report.local.has(report.key),false);
  assert.equal(report.$('authToken').value,'');
  assert.equal(report.$('authToken').dataset.role,'');
  assert.match(report.$('reportAuthStatus').textContent,/登入已失效/);

  const product = harness({initial:'operator-token',product:true});
  product.response('/v1/auth/me',200,product.user('operator','db_operator'));
  product.start();await drain();
  assert.equal(product.$('loadTasks').count,1);
  assert.equal(product.$('sourceBrowserLoad').count,1);
  product.fire('pagehide');assert.equal(product.$('authToken').value,'');
  product.fire('pageshow',{persisted:true});await drain();
  assert.equal(product.$('sourceBrowserLoad').count,2);
  product.response('/v1/auth/logout',200,{});
  product.$('reportLogoutBtn').click();await drain();
  assert.equal(product.local.has(product.key),false);
  assert.equal(product.$('reportLoginLink').hidden,false);
  assert.equal(product.calls.at(-1).url,'/v1/auth/logout');
  assert.equal(product.calls.at(-1).options.method,'POST');

  const insecure = harness({initial:'previous',protocol:'http:',hostname:'192.168.0.8'});
  insecure.response('/v1/auth/me',200,insecure.user('viewer'));
  insecure.start();
  assert.match(insecure.$('reportAuthStatus').textContent,/未加密/);
  assert.equal(insecure.calls.length,0);
  assert.equal(insecure.local.get(insecure.key),'previous');
  insecure.window.SrafSession.acknowledge();
  insecure.fire('pageshow',{persisted:true});await drain();
  assert.equal(insecure.calls.length,1);
  assert.equal(insecure.$('authToken').value,'previous');
  insecure.local.set(insecure.key,'other-tab');
  insecure.fire('storage',{key:insecure.key});await drain();
  assert.equal(insecure.calls.length,1,'other tab identity invalidates HTTP transport consent');
  assert.equal(insecure.$('authToken').value,'');
  await assert.rejects(insecure.window.SrafSession.request('https://unrelated.invalid/v1/auth/me',{}));

  const stale = harness({initial:'stale'});
  stale.response('/v1/auth/me',401,{});
  stale.start();await drain();
  assert.equal(stale.local.has(stale.key),false);
  assert.equal(stale.$('listJobsBtn').count,0);

  const offline = harness({initial:'valid'});
  offline.response('/v1/auth/me',503,{});
  offline.start();await drain();
  assert.equal(offline.local.get(offline.key),'valid');
  assert.match(offline.$('reportAuthStatus').textContent,/無法確認/);
  assert.equal(offline.$('listJobsBtn').count,0);

  const race = harness({initial:'old'});
  let finish;
  race.responders.set('/v1/auth/me',()=>new Promise(resolve=>{ finish=resolve; }));
  race.start();
  race.local.set(race.key,'new');
  race.response('/v1/auth/me',200,race.user('new_owner','superuser'));
  race.fire('storage',{key:race.key});await drain();
  finish({status:401,ok:false});await drain();
  assert.equal(race.local.get(race.key),'new');
  assert.match(race.$('reportAuthUser').textContent,/new_owner/);
  console.log('SRAF shared account session: PASS');
})().catch(err=>{console.error(err);process.exitCode=1;});
