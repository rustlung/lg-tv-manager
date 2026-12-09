const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.join(__dirname, '..', 'src', 'lg_tv_manager', 'static');
const source = fs.readFileSync(path.join(root, 'speed-test.js'), 'utf8')
  .replace(/^import .*\n/gm, '').replaceAll('export function ', 'function ');
const route = fs.readFileSync(path.join(root, 'diagnostics.js'), 'utf8');
const routeState = route.match(/export function routeState\(value\) \{[\s\S]*?\n\}/)[0].replace('export ', '');
const id = 'b'.repeat(32);
const result = (source, average, overrides = {}) => ({source, status:'success', error:null,
  requested_bytes:10_000_000, downloaded_bytes:10_000_000, http_status:200,
  total_ms:1000, ttfb_ms:100, average_mbps:average, transfer_mbps:average + 5,
  colo:'AMS', ...overrides});
const items = [result('server_direct', 137.91, {colo:'ARN'}), result('server_vpn', 15.69), result('tv', 24.41)];
const operation = (state, results = items, routeConsistent = true, mode = 'quick') => ({
  id, mode, state, started_at:'2026-12-10T12:00:00Z',
  finished_at:state === 'finished' ? '2026-12-10T12:00:09Z' : null,
  results, route_consistent:routeConsistent,
});
const response = (status, data) => ({status, ok:status >= 200 && status < 300, json:async () => data});

function harness(replies, waitMs = 270000) {
  const elements = new Map(), timers = new Map(), calls = [];
  let nextTimer = 0, active = true, blocked = false;
  const makeNode = tag => ({tag, children:[], dataset:{}, style:{}, hidden:false, textContent:'', className:'',
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
  });
  const document = {
    getElementById(key) { if (!elements.has(key)) elements.set(key, makeNode('div')); return elements.get(key); },
    createElement:makeNode,
  };
  const context = vm.createContext({document, Date, Intl, Number, Object, Math,
    setTimeout(fn) { const key = ++nextTimer; timers.set(key, fn); return key; },
    clearTimeout(key) { timers.delete(key); },
  });
  vm.runInContext(routeState + '\n' + source + '\nglobalThis.hooks = {createSpeedTest, validSpeed, routeState};', context);
  const fetcher = async (url, options) => { calls.push({url, options}); return replies.shift() || response(503, {}); };
  const controller = context.hooks.createSpeedTest({isActive:() => active, isBlocked:() => blocked, fetcher, pollMs:1, waitMs});
  const runTimer = async () => { const [key, fn] = timers.entries().next().value || []; if (key) { timers.delete(key); await fn(); } };
  const allText = item => [item.textContent, ...item.children.flatMap(allText)].join(' ');
  return {controller, calls, timers, runTimer, elements, allText, hooks:context.hooks,
    setActive(value) { active = value; controller.sync(); },
    setBlocked(value) { blocked = value; },
  };
}

(async () => {
  const h = harness([response(202, operation('running', [])), response(200, operation('running', items.slice(0, 1))),
    response(200, operation('running', items.slice(0, 2))), response(200, operation('finished'))]);
  assert.equal(h.calls.length, 0);
  assert.equal(h.elements.get('speed-empty').hidden, false);
  await h.controller.start('quick'); await h.controller.start('extended');
  assert.equal(h.calls.length, 1);
  assert.equal(JSON.parse(h.calls[0].options.body).mode, 'quick');
  assert.equal(h.calls[0].options.headers['X-LG-TV-Action'], '1');
  assert.equal(h.elements.get('speed-quick').disabled, true);
  await h.runTimer();
  assert.match(h.elements.get('speed-progress').textContent, /1 из 3/);
  assert.match(h.allText(h.elements.get('speed-sources').children[1]), /Измерение/);
  assert.match(h.allText(h.elements.get('speed-sources').children[0]), /137,91 Мбит/);
  h.setActive(false); assert.equal(h.timers.size, 0);
  h.setActive(true); await h.runTimer();
  assert.match(h.elements.get('speed-progress').textContent, /2 из 3/);
  await h.runTimer();
  assert.match(h.elements.get('speed-progress').textContent, /3 из 3/);
  assert.equal(h.elements.get('speed-quick').disabled, false);
  assert.equal(h.elements.get('speed-sources').children[0].children[2].children[0].style.width, '100%');
  assert.match(h.allText(h.elements.get('speed-sources')), /ARN/);
  assert.match(h.elements.get('speed-meta').textContent, /9 с/);
  assert.match(h.elements.get('speed-route').textContent, /не абсолютная гарантия/);

  const partial = harness([response(200, operation('finished', [items[0], items[1],
    result('tv', null, {status:'failed', error:'ssh_unavailable', downloaded_bytes:null, http_status:null, total_ms:null, ttfb_ms:null, transfer_mbps:null, colo:null})], false, 'extended'))]);
  await partial.controller.start('extended');
  assert.equal(JSON.parse(partial.calls[0].options.body).mode, 'extended');
  assert.match(partial.allText(partial.elements.get('speed-sources').children[2]), /Скорость недоступна/);
  assert.match(partial.allText(partial.elements.get('speed-sources').children[2]), /SSH недоступен/);
  assert.match(partial.elements.get('speed-route').textContent, /менялась/);
  assert.match(partial.allText(partial.elements.get('speed-sources').children[2]), /Получено —/);
  assert.equal(partial.hooks.validSpeed(result('tv', 50, {downloaded_bytes:5_000_000})), false);
  assert.match(partial.hooks.routeState(null).text, /определить не удалось/);

  const blocked = harness([]); blocked.setBlocked(true); await blocked.controller.start('quick'); assert.equal(blocked.calls.length, 0);
  const conflict = harness([response(409, {})]); await conflict.controller.start('quick');
  assert.match(conflict.controller.snapshot().message, /Другая сетевая операция/);
  const retry = harness([response(202, operation('running', [])), response(503, {}), response(200, operation('finished'))]);
  await retry.controller.start('quick'); await retry.runTimer();
  assert.match(retry.controller.snapshot().message, /временно потеряна/);
  assert.equal(retry.calls.filter(call => call.options.method === 'POST').length, 1);
  await retry.runTimer(); assert.equal(retry.controller.snapshot().operationId, null);
  const lost = harness([response(202, operation('running', [])), response(404, {})]);
  await lost.controller.start('quick'); await lost.runTimer(); assert.equal(lost.timers.size, 0);
  const timeout = harness([response(202, operation('running', []))], -1);
  await timeout.controller.start('quick'); await timeout.runTimer();
  assert.match(timeout.controller.snapshot().message, /Время ожидания истекло/);
  assert.equal(timeout.calls.length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
