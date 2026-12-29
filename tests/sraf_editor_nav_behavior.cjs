'use strict';
/* Offline contract for 9002 Editor route landing + layout stability; no API access. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const script = fs.readFileSync(path.join(__dirname, '..', 'sra_api', 'static', 'editor_auth_nav.js'), 'utf8');
const events = {};
const effects = [];
const nav = {dispatchEvent: event => effects.push(['close',event.type])};
const ids = {mainNav:nav, authPassword:{addEventListener(){}}};
const state = {user:{role:'data_reader'}};
const window = {
  location:{hash:'#search'},
  addEventListener(type,callback){events[type]=callback;}
};
const context = {
  state, window, $:id=>ids[id], Event,
  setStatus:(...args)=>effects.push(['status',...args]),
  switchMainTab:(...args)=>effects.push(['switchMainTab',...args]),
  newDoc:()=>effects.push(['newDoc'])
};
vm.runInNewContext(script, context, {filename:'editor_auth_nav.js'});

function route(hash) {
  effects.length=0;
  window.location.hash=hash;
  events.hashchange();
  return effects.slice();
}
assert.ok(route('#search').some(x=>x[0]==='switchMainTab'&&x[1]==='search'));
assert.ok(route('#account').some(x=>x[0]==='switchMainTab'&&x[1]==='account'));
assert.ok(route('#account-audit').some(x=>x[0]==='switchMainTab'&&x[1]==='account-audit'));
assert.ok(route('#stats').some(x=>x[0]==='switchMainTab'&&x[1]==='stats'&&x[2].source==='document'));
assert.ok(route('#new-document').some(x=>x[0]==='newDoc'));
assert.ok(route('#review').some(x=>x[0]==='status'&&x[1]==='accountStatus'));
assert.ok(!route('#review').some(x=>x[0]==='switchMainTab'&&x[1]==='review'));
state.user.role='superuser';
assert.ok(route('#review').some(x=>x[0]==='switchMainTab'&&x[1]==='review'));
assert.equal(route('#invalid-or-token').length,0);
state.user=null;
assert.equal(route('#account').length,0);
state.user={role:'superuser'};

assert.ok(route('#account').some(x=>x[0]==='close'&&x[1]==='sraf:close-navigation'));
console.log('SRAF Editor feature deep-links: PASS');
