const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = path.join(__dirname, '..', 'src', 'lg_tv_manager', 'static');
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    textContent:'', className:'', lastElementChild:{textContent:''},
    replaceChildren(...children) { this.children = children; },
    append(...children) { this.children.push(...children); },
  });
  return elements.get(id);
};
const document = {
  body:{dataset:{refreshMs:'5000', historySeconds:'1800', tvHost:'192.0.2.10'}},
  getElementById:element,
  createElement:() => ({textContent:''}),
};
const source = fs.readFileSync(path.join(root, 'app.js'), 'utf8')
  .replace(/^import .*\n/gm, '')
  .replace(/^let diagnostics, speedTest;[\s\S]*?(?=const number =)/m, '')
  .split("for (const item of document.querySelectorAll('.nav-item'))")[0];
const context = vm.createContext({document, Intl, Date, console, setTimeout, clearTimeout});
vm.runInContext(source + '\nglobalThis.hooks = {renderNetwork};', context);
const rows = id => Object.fromEntries(element(id).children.filter((_, index) => index % 2 === 0)
  .map((item, index) => [item.textContent, element(id).children[index * 2 + 1].textContent]));

const online = {state:'online'};
const metrics = {is_fresh:true, collected_at:'2026-12-09T12:00:00Z', network:{interface:'wlan0', rx_bytes_per_second:125000, tx_bytes_per_second:null, wifi_signal_dbm:-55, rx_errors:0}};
const vpn = {controller_available:true, vpn:{active_state:'known', active_profile_ids:['a'], xray_running:true, proxy_reachable:false}};
context.hooks.renderNetwork(online, metrics, vpn, {profiles:[{id:'a', name:'Домашний профиль'}]});
assert.equal(element('network-rx-value').textContent, '1');
assert.equal(element('network-tx-value').textContent, '—');
assert.equal(rows('network-details')['Шум Wi-Fi'], 'Недоступно');
assert.equal(rows('network-details')['RX: ошибки / отброшено'], '0 / Недоступно');
assert.equal(rows('network-vpn-details')['Активный профиль'], 'Домашний профиль');
assert.equal(rows('network-vpn-details').SOCKS5, 'Проверенный ресурс недоступен');
context.hooks.renderNetwork({state:'offline'}, {...metrics, is_fresh:false}, {controller_available:false}, null);
assert.equal(element('network-rx-value').textContent, '—');
assert.match(element('network-notice').textContent, /устарел/);
assert.equal(rows('network-vpn-details').Xray, 'Неизвестно');
context.hooks.renderNetwork(null, null, null, null);
assert.match(element('network-notice').textContent, /ошибк|Нет ответа/i);
assert.equal(rows('network-vpn-details')['VPN Controller'], 'Состояние неизвестно (ошибка API)');

const chartSource = fs.readFileSync(path.join(root, 'charts.js'), 'utf8');
const svgNodes = [];
const chartDocument = {
  createElement:() => ({textContent:'', className:''}),
  createElementNS:(_ns, tag) => {
    const node = {tag, attrs:{}, children:[], setAttribute(key, value) { this.attrs[key] = value; }, append(child) { this.children.push(child); }};
    svgNodes.push(node); return node;
  },
};
const chartContext = vm.createContext({document:chartDocument, Intl, Date});
vm.runInContext(chartSource.replaceAll('export function ', 'function ') + '\nglobalThis.hooks = {lineSegments, renderTrafficChart};', chartContext);
const now = Date.parse('2026-12-09T12:00:00Z');
const points = [
  {timestamp:'2026-12-09T11:50:00Z', state:'online', network:{rx_bytes_per_second:125000, tx_bytes_per_second:250000}},
  {timestamp:'2026-12-09T11:50:05Z', state:'online', network:{rx_bytes_per_second:250000, tx_bytes_per_second:null}},
  {timestamp:'2026-12-09T11:50:10Z', state:null, network:null},
  {timestamp:'2026-12-09T11:50:15Z', state:'online', network:{rx_bytes_per_second:null, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:50:20Z', state:'online', network:{rx_bytes_per_second:125000, tx_bytes_per_second:250000}},
];
const segments = chartContext.hooks.lineSegments(points, p => p.network?.rx_bytes_per_second ?? null, now, 1800000, 12500);
assert.equal(segments.length, 2);
assert.equal(segments[0].length, 2);
assert.equal(segments[1].length, 1);
const regularWithGap = [
  {timestamp:'2026-12-09T11:50:00Z', state:'online', network:{rx_bytes_per_second:125000, tx_bytes_per_second:250000}},
  {timestamp:'2026-12-09T11:50:05Z', state:'online', network:{rx_bytes_per_second:250000, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:51:00Z', state:'online', network:{rx_bytes_per_second:375000, tx_bytes_per_second:250000}},
  {timestamp:'2026-12-09T11:51:05Z', state:'online', network:{rx_bytes_per_second:125000, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:51:10Z', state:'offline', network:{rx_bytes_per_second:125000, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:51:15Z', state:'online', network:{rx_bytes_per_second:125000, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:51:20Z', state:'online', network:{rx_bytes_per_second:null, tx_bytes_per_second:null}},
  {timestamp:'2026-12-09T11:51:25Z', state:'online', network:{rx_bytes_per_second:250000, tx_bytes_per_second:125000}},
  {timestamp:'2026-12-09T11:51:30Z', state:'online', network:{rx_bytes_per_second:375000, tx_bytes_per_second:250000}},
];
for (const key of ['rx_bytes_per_second', 'tx_bytes_per_second']) {
  const actual = chartContext.hooks.lineSegments(regularWithGap, point => point.network?.[key] ?? null, now, 1800000, 12500);
  assert.deepEqual(Array.from(actual, segment => segment.length), [2, 2, 1, 2]);
}
const chart = {replaceChildren(...children) { this.children = children; }, append(child) { this.children.push(child); }};
chartContext.hooks.renderTrafficChart(chart, points, {now, retentionMs:1800000, gapMs:12500});
assert.equal(chart.children[0].tag, 'svg');
assert.equal(svgNodes.filter(node => node.tag === 'polyline').length, 2);
const before = svgNodes.length;
chartContext.hooks.renderTrafficChart(chart, regularWithGap, {now, retentionMs:1800000, gapMs:12500});
const rendered = svgNodes.slice(before);
assert.equal(rendered.filter(node => node.tag === 'polyline').length, 6);
assert.equal(rendered.filter(node => node.tag === 'circle').length, 2);
chartContext.hooks.renderTrafficChart(chart, [], {now, retentionMs:1800000, gapMs:12500});
assert.match(chart.children[0].textContent, /данных нет/);
