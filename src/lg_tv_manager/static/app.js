import {renderChart} from './charts.js';

const $ = id => document.getElementById(id);
const refreshMs = Math.max(1000, Number(document.body.dataset.refreshMs) || 5000);
const retentionMs = (Number(document.body.dataset.historySeconds) || 1800) * 1000;
const historyLabel = document.body.dataset.historyLabel || '30 мин';
const labels = {running:'Запущено', stopped:'Не запущено', not_installed:'Не установлено', unknown:'Состояние неизвестно', offline:'Телевизор недоступен'};
const state = {tab:'home', actionBusy:false, refreshPromise:null, timer:null, toastTimer:null, info:null, metrics:null, apps:[]};
const number = value => new Intl.NumberFormat('ru-RU', {maximumFractionDigits:1}).format(value);
const percent = value => value == null ? '—' : `${number(value)} %`;
const time = value => value ? new Date(value).toLocaleString('ru-RU', {dateStyle:'short', timeStyle:'medium'}) : '—';
const uptime = value => {
  if (value == null) return 'Недоступно';
  const seconds = Math.floor(value), days = Math.floor(seconds / 86400), hours = Math.floor(seconds % 86400 / 3600), minutes = Math.floor(seconds % 3600 / 60);
  return [days ? `${days} д` : null, hours ? `${hours} ч` : null, `${minutes} мин`].filter(Boolean).join(' ');
};

function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#icon-${name}`); svg.append(use); return svg;
}

function setText(id, value) { $(id).textContent = value; }
function setMeter(id, value) { $(id).style.width = `${Math.max(0, Math.min(100, Number(value) || 0))}%`; }
function rows(id, values) {
  const list = $(id); list.replaceChildren();
  for (const [label, value] of values) {
    const dt = document.createElement('dt'); dt.textContent = label;
    const dd = document.createElement('dd'); dd.textContent = value;
    list.append(dt, dd);
  }
}

function renderStatus(info) {
  state.info = info;
  const online = info?.state === 'online';
  const element = $('connection'); element.className = `status-pill ${info == null ? 'loading' : online ? 'online' : 'offline'}`;
  element.lastElementChild.textContent = info == null ? 'Статус неизвестен' : online ? 'В сети' : 'Не в сети';
  setText('tv-model', info == null ? 'Нет ответа от сервиса' : online ? (info.info?.model_name || 'LG webOS TV') : 'Телевизор недоступен');
  setText('setting-model', info?.info?.model_name || '—');
  setText('setting-webos', info?.info?.webos_version || '—');
}

function renderMetrics(metrics) {
  state.metrics = metrics;
  const fresh = metrics?.is_fresh && metrics?.ram && metrics?.swap;
  const notice = $('data-notice');
  const stale = Boolean(metrics?.collected_at && !fresh);
  notice.className = `notice ${metrics == null ? 'error' : fresh ? 'fresh' : stale ? 'stale' : metrics.state === 'offline' ? 'offline' : 'loading'}`;
  notice.textContent = metrics == null ? 'Нет ответа от сервиса' : fresh ? 'Показатели актуальны' : stale ? 'Нет актуальных данных · показано время последнего успешного замера' : metrics.state === 'offline' ? 'Мониторинг недоступен' : 'Ожидание данных мониторинга';
  const ram = fresh ? metrics.ram : null, swap = fresh ? metrics.swap : null;
  setText('ram-value', ram ? percent(ram.used_excluding_cache_percent) : '—');
  setText('ram-detail', ram ? `${number(ram.used_excluding_cache_mib)} из ${number(ram.total_mib)} МиБ без buffers/cache` : 'Нет актуальных данных');
  setText('ram-free', ram ? `Фактически свободно: ${number(ram.free_mib)} МиБ` : '—');
  setMeter('ram-meter', ram?.used_excluding_cache_percent);
  setText('available-value', ram ? `${number(ram.available_estimate_mib)} МиБ` : '—');
  setText('swap-value', swap ? percent(swap.used_percent) : '—');
  setText('swap-detail', swap ? `${number(swap.used_mib)} из ${number(swap.total_mib)} МиБ` : 'Нет актуальных данных');
  setMeter('swap-meter', swap?.used_percent);
  setText('cpu-value', fresh ? percent(metrics.extended?.cpu_percent) : '—');
  setMeter('cpu-meter', fresh ? metrics.extended?.cpu_percent : null);
  setText('last-updated', `Последний успешный замер: ${time(metrics?.collected_at)}${stale ? ' · данные устарели' : ''}`);
  const ex = fresh ? metrics.extended || {} : {};
  rows('memory-details', [
    ['Всего RAM', ram ? `${number(ram.total_mib)} МиБ` : '—'],
    ['Используется, включая cache', ram ? `${number(ram.used_mib)} МиБ` : '—'],
    ['Используется без buffers/cache', ram ? `${number(ram.used_excluding_cache_mib)} МиБ · ${percent(ram.used_excluding_cache_percent)}` : '—'],
    ['Фактически свободно', ram ? `${number(ram.free_mib)} МиБ` : '—'],
    ['Buffers', ram ? `${number(ram.buffers_mib)} МиБ` : '—'],
    ['Cache', ram ? `${number(ram.cached_mib)} МиБ` : '—'],
    ['Доступно, оценка', ram ? `${number(ram.available_estimate_mib)} МиБ` : '—'],
  ]);
  rows('system-details', [
    ['Swap', swap ? `${number(swap.used_mib)} / ${number(swap.total_mib)} МиБ` : '—'],
    ['Свободно swap', swap ? `${number(swap.free_mib)} МиБ` : '—'],
    ['Чтение swap', ex.swap_in_kib_per_second == null ? 'Недоступно' : `${number(ex.swap_in_kib_per_second)} КиБ/с`],
    ['Запись swap', ex.swap_out_kib_per_second == null ? 'Недоступно' : `${number(ex.swap_out_kib_per_second)} КиБ/с`],
    ['Загрузка CPU', percent(ex.cpu_percent)],
    ['I/O wait', percent(ex.io_wait_percent)],
    ['Время работы ТВ', uptime(ex.uptime_seconds)],
    ['Системное время ТВ', ex.tv_time_utc ? `${time(ex.tv_time_utc)} (местное)` : 'Недоступно'],
    ['Разница с сервером', ex.clock_skew_seconds == null ? 'Недоступно' : `${number(ex.clock_skew_seconds)} с`],
  ]);
  const warning = $('clock-warning');
  warning.hidden = ex.clock_skew_seconds == null || Math.abs(ex.clock_skew_seconds) <= 60;
  warning.textContent = warning.hidden ? '' : 'Время телевизора отличается от времени сервера более чем на минуту.';
}

function button(label, type, app, disabled, className) {
  const item = document.createElement('button'); item.type = 'button';
  item.className = `button ${className}`; item.append(icon(type === 'launch' ? 'play' : type === 'close' ? 'stop' : type === 'restart' ? 'restart' : 'switch'));
  item.append(document.createTextNode(label)); item.disabled = disabled || state.actionBusy;
  item.addEventListener('click', () => operate(`/api/v1/tv/apps/${encodeURIComponent(app.app_id)}/${type}`));
  return item;
}

function renderApps(apps) {
  state.apps = apps;
  const list = $('app-list'); list.replaceChildren();
  if (!apps.length) { const empty = document.createElement('div'); empty.className = 'card empty-card'; empty.textContent = 'Нет приложений в реестре'; list.append(empty); }
  for (const app of apps) {
    const card = document.createElement('article'); card.className = 'card app-card';
    const heading = document.createElement('div'); heading.className = 'app-heading';
    const logo = document.createElement('span'); logo.className = `app-icon ${app.app_id.includes('twitch') ? 'twitch' : 'kino'}`; logo.append(icon('tv'));
    const titleBox = document.createElement('div');
    const title = document.createElement('div'); title.className = 'app-title'; title.textContent = app.name;
    const status = document.createElement('div'); status.className = `app-state ${app.state}`; status.textContent = labels[app.state] || 'Состояние неизвестно';
    titleBox.append(title, status); heading.append(logo, titleBox);
    const actions = document.createElement('div'); actions.className = 'app-actions';
    const usable = app.manageable && (app.state === 'running' || app.state === 'stopped');
    if (app.state === 'stopped') actions.append(button('Запустить', 'launch', app, !usable, 'primary'));
    if (app.state === 'running') {
      actions.append(button('Завершить', 'close', app, !usable, 'subtle-danger'));
      actions.append(button('Перезапустить', 'restart', app, !usable, 'secondary'));
    }
    if (usable) {
      const switchButton = button('Переключиться', 'switch', app, false, 'secondary wide');
      switchButton.setAttribute('aria-describedby', `switch-help-${app.app_id.replace(/[^a-z0-9]/gi, '-')}`);
      actions.append(switchButton);
    }
    const help = document.createElement('p'); help.className = 'app-help';
    help.id = `switch-help-${app.app_id.replace(/[^a-z0-9]/gi, '-')}`;
    help.textContent = 'При переключении другое управляемое приложение будет завершено.';
    card.append(heading, actions); if (usable) card.append(help); list.append(card);
  }
  $('close-all').disabled = state.actionBusy || !apps.some(app => app.state === 'running');
}

function renderProcesses(data) {
  const table = $('process-table'), empty = $('process-empty'), body = $('process-body'); body.replaceChildren();
  const processes = data?.is_fresh ? data.processes || [] : [];
  table.hidden = processes.length === 0; empty.hidden = processes.length > 0;
  if (!processes.length) { empty.textContent = data?.is_fresh ? 'Список процессов пуст' : 'Нет актуальных данных о процессах'; return; }
  for (const process of processes) {
    const row = document.createElement('tr');
    for (const [label, value] of [['PID',process.pid], ['Процесс',process.name], ['RSS',`${number(process.rss_kib)} КиБ`], ['VSZ',`${number(process.vsz_kib)} КиБ`], ['RAM',percent(process.rss_of_total_ram_percent)]]) {
      const cell = document.createElement('td'); cell.dataset.label = label;
      if (label === 'Процесс') { cell.className = 'process-name'; const span = document.createElement('span'); span.textContent = value; cell.append(span); }
      else cell.textContent = value;
      row.append(cell);
    }
    body.append(row);
  }
}

function renderHistory(points) {
  const now = Date.now(), gapMs = refreshMs * 2.5;
  const options = {now, retentionMs, gapMs};
  renderChart($('chart-ram'), points, point => point.ram_used_excluding_cache_mib, {label:`Использование RAM за последние ${historyLabel}`, ceiling:state.metrics?.ram?.total_mib, ...options});
  renderChart($('chart-swap'), points, point => point.swap_used_mib, {label:`Использование swap за последние ${historyLabel}`, ceiling:state.metrics?.swap?.total_mib, ...options});
  renderChart($('chart-cpu'), points, point => point.extended?.cpu_percent, {label:`Загрузка CPU за последние ${historyLabel}`, ceiling:100, ...options});
  renderChart($('chart-swap-in'), points, point => point.extended?.swap_in_kib_per_second, {label:`Чтение swap за последние ${historyLabel}`, alternate:true, ...options});
  renderChart($('chart-swap-out'), points, point => point.extended?.swap_out_kib_per_second, {label:`Запись swap за последние ${historyLabel}`, alternate:true, ...options});
}

function renderEvents(events) {
  const list = $('event-list'); list.replaceChildren();
  if (!events?.length) { const item = document.createElement('li'); item.textContent = 'Событий пока нет'; list.append(item); return; }
  const kinds = {tv_connection:'Соединение с ТВ', launch:'Запуск', close:'Завершение', restart:'Перезапуск', switch:'Переключение', 'close-all':'Завершение всех'};
  const results = {success:'Выполнено', partial:'Частично', error:'Ошибка', online:'В сети'};
  for (const event of events) {
    const item = document.createElement('li');
    const title = document.createElement('strong'); title.textContent = `${kinds[event.kind] || event.kind}: ${results[event.result] || event.result}`;
    const detail = document.createElement('span'); detail.textContent = [event.app_id, event.detail].filter(Boolean).join(' · ');
    const date = document.createElement('time'); date.dateTime = event.timestamp; date.textContent = time(event.timestamp);
    item.append(title, detail, date); list.append(item);
  }
}

async function getJson(path) {
  const response = await fetch(path, {cache:'no-store'});
  if (!response.ok) throw new Error('Сервис временно недоступен');
  return response.json();
}

async function getOptional(path) {
  try { return await getJson(path); }
  catch { return null; }
}

async function loadData() {
  renderStatus(await getOptional('/api/v1/tv/status'));
  if (document.hidden) return;
  renderMetrics(await getOptional('/api/v1/tv/metrics'));
  if (document.hidden) return;
  const apps = await getOptional('/api/v1/tv/apps');
  if (apps) renderApps(apps.apps); else {
    $('app-list').textContent = 'Состояние приложений недоступно'; $('close-all').disabled = true;
  }
  if (state.tab === 'resources' && !document.hidden) {
    renderProcesses(await getOptional('/api/v1/tv/processes'));
    if (document.hidden) return;
    const history = await getOptional('/api/v1/tv/metrics/history');
    renderHistory(history?.points || []);
  }
  if (state.tab === 'settings' && !document.hidden) {
    const events = await getOptional('/api/v1/tv/events');
    renderEvents(events?.events);
  }
}

function schedule() {
  clearTimeout(state.timer); state.timer = null;
  if (!document.hidden && !state.actionBusy) state.timer = setTimeout(refresh, refreshMs);
}

function refresh() {
  if (document.hidden || state.actionBusy) return Promise.resolve();
  if (state.refreshPromise) return state.refreshPromise;
  state.refreshPromise = loadData().catch(() => {
    renderStatus(null); renderMetrics(null);
  }).finally(() => { state.refreshPromise = null; schedule(); });
  return state.refreshPromise;
}

function toast(message, error = false) {
  const element = $('toast'); element.textContent = message; element.className = `toast${error ? ' error' : ''}`; element.hidden = false;
  clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => { element.hidden = true; }, 7000);
}

async function operate(path) {
  if (state.actionBusy) return;
  state.actionBusy = true; clearTimeout(state.timer);
  if (state.refreshPromise) await state.refreshPromise;
  renderApps(state.apps);
  toast('Выполняется операция…');
  try {
    const response = await fetch(path, {method:'POST', headers:{'X-LG-TV-Action':'1'}});
    const data = await response.json();
    if (!response.ok || data.success === false) {
      const detail = data.results?.map(item => `${item.app_id || 'Все'}: ${item.detail}`).join('; ');
      toast(detail || data.error?.message || 'Операция не выполнена', true);
    } else toast(data.results?.map(item => item.detail).join('; ') || 'Готово');
  } catch { toast('Нет ответа от сервиса', true); }
  finally { state.actionBusy = false; await refresh(); }
}

for (const item of document.querySelectorAll('.nav-item')) item.addEventListener('click', async () => {
  const tab = item.dataset.tab; if (tab === state.tab) return;
  state.tab = tab;
  for (const nav of document.querySelectorAll('.nav-item')) {
    nav.classList.toggle('active', nav === item);
    if (nav === item) nav.setAttribute('aria-current', 'page'); else nav.removeAttribute('aria-current');
  }
  for (const panel of document.querySelectorAll('.panel')) {
    const selected = panel.id === `panel-${tab}`; panel.hidden = !selected; panel.classList.toggle('active', selected);
  }
  if (state.refreshPromise) await state.refreshPromise;
  await refresh();
});

const dialog = $('confirm-dialog');
$('close-all').addEventListener('click', () => { if (!state.actionBusy) dialog.showModal(); });
$('cancel-close').addEventListener('click', () => dialog.close());
$('confirm-close').addEventListener('click', () => { dialog.close(); operate('/api/v1/tv/apps/close-all'); });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { clearTimeout(state.timer); state.timer = null; }
  else if (state.refreshPromise) state.refreshPromise.then(() => refresh());
  else refresh();
});
refresh();
