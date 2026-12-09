const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'src', 'lg_tv_manager', 'static', 'diagnostics.js'), 'utf8')
  .replaceAll('export function ', 'function ');
const operationId = 'a'.repeat(32);
const startTime = '2026-12-10T12:00:00Z';
const finishTime = '2026-12-10T12:00:08Z';
const targets = ['internet', 'kinopub', 'twitch', 'youtube', 'google'];
const sources = ['server_direct', 'server_vpn', 'tv'];
const item = (source, kind, target, overrides = {}) => ({
  source, kind, target, checked_at:finishTime, reachable:true,
  http_status:kind === 'https' ? target === 'twitch' ? 401 : 200 : null,
  dns_ms:source === 'server_vpn' ? null : 8, tcp_ms:source === 'server_vpn' ? null : 12,
  tls_ms:source === 'server_vpn' ? null : 30, ttfb_ms:source === 'server_vpn' ? null : 40,
  total_ms:kind === 'https' ? 120 : null, error:null, ...overrides,
});
const results = [item('server_direct', 'icmp', 'tv'), item('server_direct', 'dns', 'internet'),
  item('tv', 'dns', 'internet'), ...sources.flatMap(source => targets.map(target => item(source, 'https', target)))];
const operation = (state, items = results, route = true) => ({
  id:operationId, state, started_at:startTime, finished_at:state === 'finished' ? finishTime : null,
  results:items, route_consistent:route,
});
const response = (status, data) => ({status, ok:status >= 200 && status < 300, json:async () => data});

function harness(replies, waitMs = 65000) {
  const elements = new Map(), timers = new Map(), calls = [];
  let nextTimer = 0, active = true;
  const makeNode = tag => ({tag, children:[], dataset:{}, hidden:false, textContent:'', className:'',
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
  });
  const document = {
    getElementById(id) { if (!elements.has(id)) elements.set(id, makeNode('div')); return elements.get(id); },
    createElement:makeNode,
  };
  const context = vm.createContext({document, Date, Intl, Object,
    setTimeout(fn) { const id = ++nextTimer; timers.set(id, fn); return id; },
    clearTimeout(id) { timers.delete(id); },
  });
  vm.runInContext(source + '\nglobalThis.hooks = {createDiagnostics, measurementState, routeState};', context);
  const fetcher = async (url, options) => { calls.push({url, options}); return replies.shift() || response(500, {}); };
  const controller = context.hooks.createDiagnostics({isActive:() => active, fetcher, pollMs:1, waitMs});
  const runTimer = async () => { const [id, fn] = timers.entries().next().value || []; if (id) { timers.delete(id); await fn(); } };
  const allText = node => [node.textContent, ...node.children.flatMap(allText)].join(' ');
  return {controller, calls, timers, runTimer, elements, allText, hooks:context.hooks, setActive(value) { active = value; controller.sync(); }};
}

(async () => {
  const complete = operation('finished', results.map(value => value.source === 'tv' && value.target === 'youtube'
    ? {...value, reachable:false, http_status:null, error:'timeout', total_ms:null} : value), false);
  const h = harness([response(202, operation('running', [])), response(200, operation('running', results.slice(0, 3))), response(200, complete)]);
  assert.equal(h.calls.length, 0, 'opening the page must not start diagnostics');
  assert.match(h.elements.get('diagnostics-state').textContent, /не запускалась/);
  await h.controller.start();
  await h.controller.start();
  assert.equal(h.calls.filter(call => call.options.method === 'POST').length, 1);
  assert.equal(h.calls[0].options.headers['X-LG-TV-Action'], '1');
  assert.equal(h.elements.get('diagnostics-check').disabled, true);
  await h.runTimer();
  assert.equal(h.controller.snapshot().current.results.length, 3);
  assert.match(h.allText(h.elements.get('diagnostics-https-body')), /Ожидается/);
  assert.match(h.elements.get('diagnostics-route').textContent, /после завершения/);
  h.setActive(false);
  assert.equal(h.timers.size, 0, 'hidden tab must pause operation polling');
  h.setActive(true);
  await h.runTimer();
  assert.equal(h.controller.snapshot().operationId, null);
  assert.equal(h.elements.get('diagnostics-check').disabled, false);
  assert.equal(h.elements.get('diagnostics-https-body').children.length, 5);
  assert.equal(h.elements.get('diagnostics-basic').children.length, 3);
  assert.equal(h.elements.get('diagnostics-https-body').children.flatMap(row => row.children).filter(cell => cell.tag === 'td').length, 15);
  assert.match(h.allText(h.elements.get('diagnostics-https-body')), /HTTP 401/);
  assert.match(h.allText(h.elements.get('diagnostics-https-body')), /Доступно/);
  assert.match(h.allText(h.elements.get('diagnostics-https-body')), /Превышено время ожидания/);
  assert.match(h.elements.get('diagnostics-route').textContent, /разные маршруты/);
  assert.match(h.elements.get('diagnostics-meta').textContent, /8 с/);
  const cell = h.elements.get('diagnostics-https-body').children[0].children[2].children[0];
  assert.equal(cell.tag, 'details');
  assert.equal(cell.children[0].tag, 'summary');
  assert.match(h.allText(cell), /DNS — TCP — TLS — TTFB —/);

  const cachedReplies = [response(200, operation('finished'))];
  const cached = harness(cachedReplies);
  await cached.controller.start();
  assert.equal(cached.calls.length, 1);
  assert.equal(cached.timers.size, 0);
  cachedReplies.push(response(202, operation('running', [])));
  await cached.controller.start();
  assert.match(cached.elements.get('diagnostics-result-label').textContent, /Предыдущий результат/);
  assert.match(cached.allText(cached.elements.get('diagnostics-https-body')), /Доступно/);
  assert.match(cached.hooks.routeState(true).text, /не абсолютная гарантия/);
  assert.match(cached.hooks.routeState(false).text, /разные маршруты/);
  assert.match(cached.hooks.routeState(null).text, /определить не удалось/);
  assert.equal(cached.hooks.measurementState(item('tv', 'https', 'twitch')).text, 'Доступно');
  assert.equal(cached.hooks.measurementState(null).text, 'Нет результата');

  const conflict = harness([response(409, {error:{code:'busy'}})]);
  await conflict.controller.start();
  assert.match(conflict.controller.snapshot().message, /Speed Test/);
  assert.equal(conflict.timers.size, 0);

  const recovery = harness([response(202, operation('running', [])), response(503, {}), response(200, operation('finished'))]);
  await recovery.controller.start(); await recovery.runTimer();
  assert.match(recovery.controller.snapshot().message, /временно потеряна/);
  assert.equal(recovery.calls.filter(call => call.options.method === 'POST').length, 1);
  await recovery.runTimer();
  assert.match(recovery.controller.snapshot().message, /завершена/);

  const lost = harness([response(202, operation('running', [])), response(404, {})]);
  await lost.controller.start(); await lost.runTimer();
  assert.match(lost.controller.snapshot().message, /не найдена/);
  assert.equal(lost.timers.size, 0);

  const timeout = harness([response(202, operation('running', []))], -1);
  await timeout.controller.start();
  await timeout.runTimer();
  assert.match(timeout.controller.snapshot().message, /Время ожидания истекло/);
  assert.equal(timeout.calls.length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
