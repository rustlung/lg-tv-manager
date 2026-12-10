import {renderChart, renderTrafficChart} from './charts.js';
import {createDiagnostics} from './diagnostics.js';
import {createSpeedTest} from './speed-test.js';

const $ = id => document.getElementById(id);
const refreshMs = Math.max(1000, Number(document.body.dataset.refreshMs) || 5000);
const retentionMs = (Number(document.body.dataset.historySeconds) || 1800) * 1000;
const historyLabel = document.body.dataset.historyLabel || '30 мин';
const labels = {running:'Запущено', stopped:'Не запущено', not_installed:'Не установлено', unknown:'Состояние неизвестно', offline:'Телевизор недоступен'};
const state = {tab:'home', actionBusy:false, refreshPromise:null, timer:null, toastTimer:null, info:null, metrics:null, apps:[], vpnProfiles:[], vpnStatus:null, vpnRouting:null, vpnRoutingTarget:null, vpnBusy:false, vpnTarget:null};
let diagnostics, speedTest;
const syncNetworkActions = () => {
  const diagnosticsBusy = Boolean(diagnostics?.snapshot().starting || diagnostics?.snapshot().operationId);
  const speedBusy = Boolean(speedTest?.snapshot().starting || speedTest?.snapshot().operationId);
  $('diagnostics-check').disabled = Boolean(diagnosticsBusy || speedBusy);
  for (const mode of ['quick', 'extended']) $(`speed-${mode}`).disabled = Boolean(diagnosticsBusy || speedBusy);
};
diagnostics = createDiagnostics({isActive:() => !document.hidden && state.tab === 'network', isBlocked:() => Boolean(speedTest?.snapshot().starting || speedTest?.snapshot().operationId), onChange:syncNetworkActions});
speedTest = createSpeedTest({isActive:() => !document.hidden && state.tab === 'network', isBlocked:() => Boolean(diagnostics?.snapshot().starting || diagnostics?.snapshot().operationId), onChange:syncNetworkActions});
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
  for (const [label, value, className] of values) {
    const dt = document.createElement('dt'); dt.textContent = label;
    const dd = document.createElement('dd'); dd.textContent = value;
    if (className) dd.className = className;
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

function renderDevMode(data) {
  const notice = $('devmode-notice');
  const messages = {
    not_configured:'Мониторинг автоматического продления не настроен',
    unavailable:'Нет данных о продлении · проверьте файл состояния',
    stale:'Данные о продлении устарели',
    error:'Последняя попытка продления завершилась ошибкой',
    success:'Последняя попытка продления успешна',
  };
  const kind = data?.state || 'unavailable';
  notice.className = `notice ${kind === 'success' ? 'fresh' : kind === 'error' || kind === 'stale' ? 'error' : 'loading'}`;
  notice.textContent = data ? messages[kind] : 'Не удалось получить состояние мониторинга';
  const errors = {script_failed:'Скрипт завершился с ошибкой', service_failed:'Сервис отклонил продление', invalid_response:'Нет подтверждения от сервиса'};
  rows('devmode-details', [
    ['Автоматическое продление', data == null ? 'Неизвестно' : data.configured ? 'Настроено' : 'Не настроено'],
    ['Расписание', data?.schedule || '—'],
    ['Последняя попытка', time(data?.last_attempt_at)],
    ['Результат', data?.last_result === 'success' ? 'Успешно' : data?.last_result === 'error' ? errors[data.error_code] || 'Ошибка' : 'Нет данных'],
    ['Последний успех', time(data?.last_success_at)],
    ['Источник токена', data?.token_source === 'ssh' ? 'SSH' : data?.token_source === 'cache' ? 'Кеш' : 'Неизвестно'],
    ['Остаток сессии', data?.remaining_seconds == null ? 'Нет данных' : uptime(data.remaining_seconds)],
  ]);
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

function renderNetwork(info, metrics, vpnStatus, profiles) {
  const online = info?.state === 'online';
  const pill = $('network-connection');
  pill.className = `status-pill ${info == null ? 'loading' : online ? 'online' : 'offline'}`;
  pill.lastElementChild.textContent = info == null ? 'Состояние ТВ неизвестно' : online ? 'ТВ в сети' : 'ТВ недоступен';
  const fresh = metrics?.is_fresh === true;
  const net = fresh ? metrics.network : null;
  const notice = $('network-notice');
  notice.className = `notice ${metrics == null ? 'error' : fresh && net ? 'fresh' : metrics?.collected_at ? 'stale' : info?.state === 'offline' ? 'offline' : 'stale'}`;
  notice.textContent = metrics == null ? 'Нет ответа от API мониторинга. Повторим запрос автоматически.' : fresh && net ? `Сетевые показатели актуальны · замер ${time(metrics.collected_at)}` : metrics?.collected_at ? `Нет актуальных сетевых данных · последний замер ${time(metrics.collected_at)} устарел` : info?.state === 'offline' ? 'Телевизор выключен или недоступен' : 'Сетевые показатели пока недоступны (возможно, SSH недоступен)';
  const shown = value => value == null ? 'Недоступно' : String(value);
  const dbm = value => value == null ? 'Недоступно' : `${number(value)} dBm`;
  const counter = value => value == null ? 'Недоступно' : new Intl.NumberFormat('ru-RU').format(value);
  const wifi = net?.interface === 'wlan0';
  rows('network-details', [
    ['Телевизор', info == null ? 'Неизвестно' : online ? 'Доступен для управления' : 'Недоступен', info == null ? 'state-unknown' : online ? 'state-online' : 'state-offline'],
    ['Адрес ТВ (настроен)', document.body.dataset.tvHost || 'Недоступно'],
    ['Активный интерфейс', shown(net?.interface)],
    ['Шлюз по умолчанию', shown(net?.gateway_ipv4)],
    ['Тип подключения', !net?.interface ? 'Недоступно' : wifi ? 'Wi-Fi' : net.interface.startsWith('eth') ? 'Ethernet' : 'Неизвестно'],
    ['Сигнал Wi-Fi', wifi ? dbm(net.wifi_signal_dbm) : net?.interface ? 'Не применяется' : 'Недоступно'],
    ['Шум Wi-Fi', wifi ? dbm(net.wifi_noise_dbm) : net?.interface ? 'Не применяется' : 'Недоступно'],
    ['SNR Wi-Fi', wifi ? (net.wifi_snr_db == null ? 'Недоступно' : `${number(net.wifi_snr_db)} дБ`) : net?.interface ? 'Не применяется' : 'Недоступно'],
    ['RX: ошибки / отброшено', `${counter(net?.rx_errors)} / ${counter(net?.rx_dropped)}`],
    ['TX: ошибки / отброшено', `${counter(net?.tx_errors)} / ${counter(net?.tx_dropped)}`],
  ]);
  for (const [id, value] of [['network-rx-value', net?.rx_bytes_per_second], ['network-tx-value', net?.tx_bytes_per_second]]) {
    setText(id, value == null ? '—' : number(value * 8 / 1000000));
  }
  const available = vpnStatus?.controller_available === true;
  const vpn = available ? vpnStatus.vpn : null;
  const activeIds = vpn?.active_profile_ids || [];
  const activeNames = (profiles?.profiles || []).filter(profile => activeIds.includes(profile.id)).map(profile => profile.name);
  const profile = vpn?.active_state === 'known' ? activeNames[0] || 'Название недоступно' : vpn?.active_state === 'ambiguous' ? `Неоднозначно: ${activeNames.join(', ') || 'названия недоступны'}` : vpn?.active_state === 'external' ? 'Внешняя конфигурация' : 'Неизвестно';
  rows('network-vpn-details', [
    ['VPN Controller', vpnStatus == null ? 'Состояние неизвестно (ошибка API)' : available ? 'Доступен' : 'Недоступен', vpnStatus == null ? 'state-unknown' : available ? 'state-online' : 'state-offline'],
    ['Активный профиль', profile],
    ['Xray', vpn?.xray_running == null ? 'Неизвестно' : vpn.xray_running ? 'Запущен' : 'Не запущен', vpn?.xray_running == null ? 'state-unknown' : vpn.xray_running ? 'state-online' : 'state-offline'],
    ['SOCKS5', vpn?.proxy_reachable == null ? 'Неизвестно' : vpn.proxy_reachable ? 'Проверенный ресурс доступен' : 'Проверенный ресурс недоступен', vpn?.proxy_reachable == null ? 'state-unknown' : vpn.proxy_reachable ? 'state-online' : 'state-offline'],
  ]);
}

async function loadNetwork() {
  const info = await getOptional('/api/v1/tv/status');
  if (document.hidden || state.tab !== 'network') return;
  const metrics = await getOptional('/api/v1/tv/metrics');
  if (document.hidden || state.tab !== 'network') return;
  const vpnStatus = await getOptional('/api/v1/vpn/status');
  if (document.hidden || state.tab !== 'network') return;
  const profiles = vpnStatus?.controller_available ? await getOptional('/api/v1/vpn/profiles') : null;
  if (document.hidden || state.tab !== 'network') return;
  renderNetwork(info, metrics, vpnStatus, profiles);
  const history = await getOptional('/api/v1/tv/metrics/history');
  if (document.hidden || state.tab !== 'network') return;
  if (history) renderTrafficChart($('chart-network-traffic'), history.points || [], {now:Date.now(), retentionMs:1800000, gapMs:refreshMs * 2.5});
  else $('chart-network-traffic').innerHTML = '<p class="chart-empty">История временно недоступна. Повторим запрос автоматически.</p>';
}

function renderEvents(events) {
  const list = $('event-list'); list.replaceChildren();
  if (!events?.length) { const item = document.createElement('li'); item.textContent = 'Событий пока нет'; list.append(item); return; }
  const kinds = {tv_connection:'Соединение с ТВ', launch:'Запуск', close:'Завершение', restart:'Перезапуск', switch:'Переключение', 'close-all':'Завершение всех', vpn_controller:'VPN Controller', vpn_switch:'Переключение VPN', vpn_switch_request:'Запрос VPN', vpn_routing:'Раздельное туннелирование'};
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

const vpnResultLabels = {switched:'Конфигурация применена', already_active:'Конфигурация уже активна; соединение этим не подтверждено', validation_failed:'Конфигурация не прошла проверку', activation_failed:'Ошибка активации', connection_failed:'Соединение недоступно', connection_failed_rolled_back:'Соединение недоступно, выполнен откат', restore_failed:'Не удалось восстановить конфигурацию', restored_connection_unavailable:'Конфигурация восстановлена, но соединение недоступно', executor_unavailable:'Исполнитель недоступен', interrupted:'Операция прервана', profile_not_found:'Профиль не найден', source_unavailable:'Исходную конфигурацию определить нельзя', routing_settings_invalid:'Настройки маршрутизации повреждены'};

function renderVpnRouting() {
  const routing = state.vpnRouting;
  const locked = state.vpnBusy || !state.vpnStatus?.controller_available || !!state.vpnStatus?.operation || state.vpnStatus?.recovery_required || !routing;
  const notice = $('vpn-routing-notice');
  notice.textContent = !state.vpnStatus?.controller_available ? 'Контроллер недоступен; состояние неизвестно.' : !routing ? 'Состояние настроек неизвестно.' : state.vpnStatus?.operation ? 'Выполняется VPN-операция…' : state.vpnStatus?.last_operation?.kind === 'routing' && state.vpnStatus.last_operation.result?.code === 'source_unavailable' ? 'Исходную конфигурацию определить нельзя. Настройки не изменены.' : 'Показано подтверждённое состояние.';
  for (const [key, id] of [['smarttwitch_direct','vpn-route-twitch'], ['kinopub_cdn_direct','vpn-route-kinopub']]) {
    const button = $(id); button.disabled = locked; button.textContent = routing ? (routing[key] ? 'Включено' : 'Выключено') : 'Неизвестно';
    button.setAttribute('aria-pressed', routing ? String(routing[key]) : 'mixed');
  }
}

function renderVpnProfiles() {
  const list = $('vpn-profiles'); list.replaceChildren();
  const query = $('vpn-search').value.trim().toLocaleLowerCase('ru-RU');
  const filtered = state.vpnProfiles.filter(profile => profile.name.toLocaleLowerCase('ru-RU').includes(query));
  setText('vpn-count', `(${state.vpnProfiles.length})`);
  if (!filtered.length) { list.textContent = query ? 'Совпадений нет' : 'Профилей пока нет'; return; }
  const active = state.vpnStatus?.vpn?.active_profile_ids || [];
  const locked = state.vpnBusy || !state.vpnStatus?.controller_available || state.vpnStatus?.operation?.state === 'running' || state.vpnStatus?.recovery_required;
  for (const profile of filtered) {
    const card = document.createElement('article'); card.className = 'card vpn-profile';
    const name = document.createElement('strong'); name.textContent = profile.name;
    const hint = document.createElement('span'); hint.className = 'muted'; hint.textContent = active.includes(profile.id) ? 'Текущая конфигурация' : 'Доступен для выбора';
    const choose = document.createElement('button'); choose.type = 'button'; choose.className = 'button primary'; choose.textContent = 'Переключить';
    choose.disabled = locked || active.includes(profile.id);
    choose.addEventListener('click', () => { state.vpnTarget = profile; setText('vpn-dialog-text', `Выбран профиль «${profile.name}». Во время переключения соединение кратковременно прервётся.`); $('vpn-dialog').showModal(); });
    card.append(name, hint, choose); list.append(card);
  }
}

function renderVpn(status, profiles) {
  state.vpnStatus = status;
  if (profiles) state.vpnProfiles = profiles.profiles || [];
  const available = Boolean(status?.controller_available);
  const pill = $('vpn-controller'); pill.className = `status-pill ${available ? 'online' : 'offline'}`;
  pill.lastElementChild.textContent = available ? 'Контроллер доступен' : 'Контроллер недоступен';
  const vpn = status?.vpn;
  const activeIds = vpn?.active_profile_ids || [];
  const activeNames = state.vpnProfiles.filter(profile => activeIds.includes(profile.id)).map(profile => profile.name);
  const activeLabel = vpn?.active_state === 'known' ? (activeNames[0] || 'Известный профиль') : vpn?.active_state === 'ambiguous' ? `Неоднозначно: ${activeNames.join(', ') || activeIds.length + ' профиля'}` : vpn?.active_state === 'external' ? 'Внешняя конфигурация' : 'Неизвестно';
  rows('vpn-details', [
    ['Xray', vpn?.xray_running == null ? 'Неизвестно' : vpn.xray_running ? 'Запущен' : 'Не запущен'],
    ['SOCKS5', vpn?.proxy_reachable == null ? 'Неизвестно' : vpn.proxy_reachable ? 'Проверенный ресурс доступен' : 'Нет соединения'],
    ['Активный профиль', activeLabel],
    ['Последняя проверка', time(vpn?.checked_at)],
    ['Последняя синхронизация', time(vpn?.synced_at || profiles?.synced_at)],
  ]);
  const notice = $('vpn-notice'); notice.className = `notice ${!available ? 'offline' : status.recovery_required ? 'error' : vpn?.proxy_reachable ? 'fresh' : 'stale'}`;
  notice.textContent = !available ? 'VPN Controller недоступен. Телевизор продолжает работать независимо от него.' : status.recovery_required ? 'Требуется восстановление VPN. Переключение временно недоступно.' : vpn?.proxy_reachable ? 'Соединение с проверенным ресурсом доступно' : vpn?.proxy_reachable === false ? 'Проверенный ресурс недоступен' : 'Состояние соединения неизвестно';
  const operation = status?.operation || status?.last_operation;
  const result = operation?.result;
  setText('vpn-operation', !operation ? 'Операций пока нет' : operation.state === 'running' ? `Выполняется ${operation.kind === 'routing' ? 'изменение маршрутизации' : 'переключение'} · ${time(operation.started_at)}` : `${vpnResultLabels[result?.code] || 'Операция завершена'}${result?.rollback ? ` · Откат: ${result.rollback.connection_restored ? 'соединение восстановлено' : result.rollback.file_restored ? 'файл восстановлен, соединение не подтверждено' : 'не подтверждён'}` : ''}`);
  renderVpnRouting();
  renderVpnProfiles();
}

async function loadVpn() {
  const status = await getOptional('/api/v1/vpn/status');
  if (document.hidden || state.tab !== 'vpn') return;
  const profiles = status?.controller_available ? await getOptional('/api/v1/vpn/profiles') : null;
  state.vpnRouting = status?.controller_available ? await getOptional('/api/v1/vpn/routing') : null;
  renderVpn(status, profiles);
}

async function setVpnRouting() {
  const target = state.vpnRoutingTarget; state.vpnRoutingTarget = null;
  if (!target || state.vpnBusy || state.vpnStatus?.operation) return;
  state.vpnBusy = true; renderVpnProfiles(); renderVpnRouting();
  try {
    const response = await fetch('/api/v1/vpn/routing', {method:'POST', headers:{'X-LG-TV-Action':'1','Content-Type':'application/json'}, body:JSON.stringify(target)});
    const data = await response.json();
    toast(response.ok ? 'Применение настроек запущено' : data.error?.message || 'Настройки не применены', !response.ok);
  } catch { toast('VPN Controller недоступен', true); }
  finally { state.vpnBusy = false; if (state.tab === 'vpn') await refresh(); }
}

async function switchVpn() {
  const profile = state.vpnTarget; state.vpnTarget = null;
  if (!profile || state.vpnBusy) return;
  state.vpnBusy = true; renderVpnProfiles();
  try {
    const response = await fetch('/api/v1/vpn/switch', {method:'POST', headers:{'X-LG-TV-Action':'1','Content-Type':'application/json'}, body:JSON.stringify({profile_id:profile.id})});
    const data = await response.json();
    toast(response.ok ? 'Переключение запущено' : data.error?.message || 'Переключение не выполнено', !response.ok);
  } catch { toast('VPN Controller недоступен', true); }
  finally { state.vpnBusy = false; if (state.tab === 'vpn') await refresh(); }
}

async function loadData() {
  const tab = state.tab;
  if (tab === 'vpn') { await loadVpn(); return; }
  if (tab === 'network') { await loadNetwork(); return; }
  if (tab === 'home') renderDevMode(await getOptional('/api/v1/devmode/renewal'));
  renderStatus(await getOptional('/api/v1/tv/status'));
  if (document.hidden || state.tab !== tab) return;
  renderMetrics(await getOptional('/api/v1/tv/metrics'));
  if (document.hidden || state.tab !== tab) return;
  const apps = await getOptional('/api/v1/tv/apps');
  if (document.hidden || state.tab !== tab) return;
  if (apps) renderApps(apps.apps); else {
    $('app-list').textContent = 'Состояние приложений недоступно'; $('close-all').disabled = true;
  }
  if (tab === 'resources') {
    renderProcesses(await getOptional('/api/v1/tv/processes'));
    if (document.hidden || state.tab !== tab) return;
    const history = await getOptional('/api/v1/tv/metrics/history');
    if (document.hidden || state.tab !== tab) return;
    renderHistory(history?.points || []);
  }
  if (tab === 'settings' && !document.hidden) {
    const events = await getOptional('/api/v1/tv/events');
    if (document.hidden || state.tab !== tab) return;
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
  diagnostics.sync();
  speedTest.sync();
  if (state.refreshPromise) await state.refreshPromise;
  await refresh();
});

const dialog = $('confirm-dialog');
$('close-all').addEventListener('click', () => { if (!state.actionBusy) dialog.showModal(); });
$('cancel-close').addEventListener('click', () => dialog.close());
$('confirm-close').addEventListener('click', () => { dialog.close(); operate('/api/v1/tv/apps/close-all'); });
$('vpn-search').addEventListener('input', renderVpnProfiles);
$('vpn-cancel').addEventListener('click', () => $('vpn-dialog').close());
$('vpn-confirm').addEventListener('click', () => { $('vpn-dialog').close(); switchVpn(); });
for (const [key, id, name] of [['smarttwitch_direct','vpn-route-twitch','SmartTwitch'], ['kinopub_cdn_direct','vpn-route-kinopub','KinoPub']]) {
  $(id).addEventListener('click', () => {
    if (!state.vpnRouting || state.vpnBusy || state.vpnStatus?.operation) return;
    state.vpnRoutingTarget = {...state.vpnRouting, [key]: !state.vpnRouting[key]};
    setText('vpn-routing-dialog-text', `${name}: ${state.vpnRoutingTarget[key] ? 'включить прямую маршрутизацию' : 'вернуть маршрутизацию профиля'}? Применение может кратковременно прервать воспроизведение.`);
    $('vpn-routing-dialog').showModal();
  });
}
$('vpn-routing-cancel').addEventListener('click', () => { state.vpnRoutingTarget = null; $('vpn-routing-dialog').close(); });
$('vpn-routing-confirm').addEventListener('click', () => { $('vpn-routing-dialog').close(); setVpnRouting(); });
$('diagnostics-check').addEventListener('click', () => diagnostics.start());
$('speed-quick').addEventListener('click', () => speedTest.start('quick'));
$('speed-extended').addEventListener('click', () => speedTest.start('extended'));
document.addEventListener('visibilitychange', () => {
  diagnostics.sync();
  speedTest.sync();
  if (document.hidden) { clearTimeout(state.timer); state.timer = null; }
  else if (state.refreshPromise) state.refreshPromise.then(() => refresh());
  else refresh();
});
refresh();
