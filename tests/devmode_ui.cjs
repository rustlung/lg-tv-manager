const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'src', 'lg_tv_manager', 'static', 'app.js'), 'utf8');
const render = source.slice(source.indexOf('function renderDevMode('), source.indexOf('function renderMetrics('));
const notice = {className:'', textContent:''};
let details;
const context = vm.createContext({
  $: id => id === 'devmode-notice' ? notice : null,
  rows: (_id, values) => { details = Object.fromEntries(values.map(([key, value]) => [key, value])); },
  time: value => value || '—',
  uptime: value => `${value} с`,
});
vm.runInContext(render + '\nglobalThis.renderDevMode = renderDevMode;', context);
const sample = {configured:true, schedule:'12:00', state:'success', last_result:'success', token_source:'cache', remaining_seconds:null};
context.renderDevMode(sample);
assert.match(notice.textContent, /успешна/);
assert.equal(details['Источник токена'], undefined);
assert.equal(details['Остаток сессии'], undefined);
context.renderDevMode({...sample, state:'error', last_result:'error', error_code:'service_failed'});
assert.match(notice.textContent, /ошибк/);
assert.match(details['Результат'], /отклонил/);
context.renderDevMode({...sample, state:'stale'});
assert.match(notice.textContent, /устарели/);
context.renderDevMode({...sample, state:'unavailable', last_result:null, token_source:null});
assert.equal(details['Результат'], 'Нет данных');
context.renderDevMode({configured:false, state:'not_configured'});
assert.equal(details['Автоматическое продление'], 'Не настроено');
context.renderDevMode(null);
assert.equal(details['Автоматическое продление'], 'Неизвестно');
