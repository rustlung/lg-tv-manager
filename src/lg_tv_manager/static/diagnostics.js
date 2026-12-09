const targets = [
  ['internet', 'Cloudflare', 'www.cloudflare.com'],
  ['kinopub', 'KinoPub', 'api.service-kp.com'],
  ['twitch', 'Twitch', 'api.twitch.tv'],
  ['youtube', 'YouTube', 'www.youtube.com'],
  ['google', 'Google', 'www.google.com'],
];
const sources = [
  ['server_direct', 'Сервер · Direct', 'Direct'],
  ['server_vpn', 'Сервер · SOCKS5', 'SOCKS5'],
  ['tv', 'Телевизор', 'TV'],
];
const basic = [
  ['server_direct', 'icmp', 'tv', 'ICMP · Сервер → ТВ', 'С домашнего сервера'],
  ['server_direct', 'dns', 'internet', 'DNS · Сервер', 'С домашнего сервера'],
  ['tv', 'dns', 'internet', 'DNS · Телевизор', 'С телевизора'],
];
const errors = {
  tv_unavailable:'Телевизор недоступен', ssh_unavailable:'SSH недоступен',
  dns_error:'Ошибка DNS', tcp_error:'Ошибка TCP', tls_error:'Ошибка TLS',
  timeout:'Превышено время ожидания', proxy_unavailable:'SOCKS5 недоступен',
  unsupported_command:'Команда не поддерживается', execution_error:'Ошибка выполнения',
  controller_unavailable:'VPN Controller недоступен', internal_error:'Внутренняя ошибка',
};
const byId = id => document.getElementById(id);
const node = (tag, text, className) => {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  return item;
};
const dateTime = value => value ? new Date(value).toLocaleString('ru-RU', {dateStyle:'short', timeStyle:'medium'}) : '—';
const milliseconds = value => value == null ? '—' : `${new Intl.NumberFormat('ru-RU', {maximumFractionDigits:2}).format(value)} мс`;
const errorText = code => code == null ? '—' : errors[code] || 'Неизвестная ошибка';
const errorCode = code => code && Object.hasOwn(errors, code) ? code : '—';
const resultKey = (source, kind, target) => `${source}:${kind}:${target}`;

export function measurementState(item) {
  if (!item) return {text:'Нет результата', className:'missing'};
  if (item.reachable === true) return {text:'Доступно', className:'online'};
  if (item.reachable === false) return {text:'Недоступно', className:'offline'};
  return {text:'Неизвестно', className:'missing'};
}

export function routeState(value) {
  if (value === true) return {text:'Маршрутизация: изменений по проверке не обнаружено. Это не абсолютная гарантия неизменности маршрута.', className:'fresh'};
  if (value === false) return {text:'Маршрутизация менялась или выполнялось переключение VPN. Результаты могли пройти через разные маршруты.', className:'stale'};
  return {text:'Согласованность маршрутизации определить не удалось. Результаты показаны без сопоставления маршрутов.', className:'stale'};
}

function detail(item, sourceName, targetName, missing, key, openKeys) {
  if (!item) {
    const empty = document.createElement('div'); empty.className = 'diagnostics-missing';
    empty.append(node('span', sourceName, 'diagnostics-source'));
    empty.append(node('strong', missing, 'diagnostics-outcome missing'));
    return empty;
  }
  const details = document.createElement('details');
  details.className = 'diagnostics-detail';
  details.dataset.key = key;
  details.open = openKeys.has(key);
  const state = measurementState(item);
  const summary = document.createElement('summary');
  summary.append(node('span', sourceName, 'diagnostics-source'));
  summary.append(node('strong', item ? state.text : missing, `diagnostics-outcome ${state.className}`));
  if (item?.kind === 'https' && item.http_status != null) summary.append(node('span', `HTTP ${item.http_status}`, 'diagnostics-code'));
  if (item?.total_ms != null) summary.append(node('span', milliseconds(item.total_ms), 'diagnostics-total'));
  if (item?.reachable === false && item.error) summary.append(node('span', errorText(item.error), 'diagnostics-error'));
  details.append(summary);
  const list = document.createElement('dl'); list.className = 'detail-list diagnostics-fields';
  for (const [label, value] of [
    ['Источник', sourceName], ['Ресурс', targetName], ['Результат', state.text],
    ['DNS', milliseconds(item.dns_ms)], ['TCP', milliseconds(item.tcp_ms)],
    ['TLS', milliseconds(item.tls_ms)], ['TTFB', milliseconds(item.ttfb_ms)],
    ['Полное время', milliseconds(item.total_ms)],
    ['HTTP-статус', item.http_status == null ? '—' : String(item.http_status)],
    ['Код ошибки', errorCode(item.error)], ['Ошибка', errorText(item.error)],
  ]) list.append(node('dt', label), node('dd', value));
  details.append(list);
  return details;
}

function renderResults(operation, previous, interrupted) {
  const openKeys = new Set(Array.from(byId('diagnostics-results').querySelectorAll?.('details[open]') || [], item => item.dataset.key));
  byId('diagnostics-empty').hidden = true;
  byId('diagnostics-results').hidden = false;
  byId('diagnostics-result-label').textContent = previous ? 'Предыдущий результат' : interrupted ? 'Полученные результаты · завершение проверки не подтверждено' : operation.state === 'running' ? 'Промежуточные результаты текущей проверки' : 'Результаты последней проверки';
  const items = new Map((operation.results || []).map(item => [resultKey(item.source, item.kind, item.target), item]));
  const missing = operation.state === 'running' ? 'Ожидается' : 'Нет результата';
  const basicList = byId('diagnostics-basic'); basicList.replaceChildren();
  for (const [source, kind, target, title, origin] of basic) {
    const card = document.createElement('article'); card.className = 'card diagnostics-basic-card';
    card.append(node('h4', title));
    const key = resultKey(source, kind, target);
    card.append(detail(items.get(key), origin, kind === 'icmp' ? 'Настроенный адрес ТВ' : 'www.cloudflare.com', missing, key, openKeys));
    basicList.append(card);
  }
  const body = byId('diagnostics-https-body'); body.replaceChildren();
  for (const [target, title, host] of targets) {
    const row = document.createElement('tr');
    const heading = node('th', title); heading.scope = 'row';
    heading.append(node('small', host)); row.append(heading);
    for (const [source, sourceName, shortName] of sources) {
      const cell = document.createElement('td'); cell.dataset.source = shortName;
      const key = resultKey(source, 'https', target);
      cell.append(detail(items.get(key), sourceName, host, missing, key, openKeys));
      row.append(cell);
    }
    body.append(row);
  }
  const route = operation.state === 'running'
    ? {text:'Согласованность маршрутизации будет определена после завершения проверки.', className:'stale'}
    : routeState(operation.route_consistent);
  const routeElement = byId('diagnostics-route'); routeElement.className = `notice diagnostics-route ${route.className}`;
  routeElement.textContent = route.text;
}

export function createDiagnostics({isActive, isBlocked = () => false, onChange = () => {}, fetcher = fetch, pollMs = 2000, waitMs = 65000} = {}) {
  let operationId = null, current = null, lastResult = null, starting = false, inFlight = false;
  let deadline = 0, pausedAt = null, timer = null, message = 'Проверка ещё не запускалась.', tone = '';
  const active = () => isActive?.() === true;
  const clearTimer = () => { clearTimeout(timer); timer = null; };
  const setMessage = (text, className = '') => { message = text; tone = className; render(); };

  function render() {
    byId('diagnostics-check').disabled = starting || operationId !== null || isBlocked();
    onChange();
    const notice = byId('diagnostics-state'); notice.className = `notice ${tone}`; notice.textContent = message;
    const meta = byId('diagnostics-meta');
    const completed = current?.state === 'finished' ? current : lastResult;
    meta.hidden = !completed;
    if (completed) {
      const duration = Date.parse(completed.finished_at) - Date.parse(completed.started_at);
      meta.textContent = `Последняя завершённая проверка: ${dateTime(completed.finished_at)} · Продолжительность: ${Number.isFinite(duration) && duration >= 0 ? new Intl.NumberFormat('ru-RU', {maximumFractionDigits:1}).format(duration / 1000) + ' с' : '—'}`;
    }
    const displayed = current?.results?.length ? current : lastResult;
    if (displayed) renderResults(displayed, displayed !== current, displayed === current && current.state === 'running' && operationId === null);
    else { byId('diagnostics-results').hidden = true; byId('diagnostics-empty').hidden = false; }
  }

  function finish(operation) {
    operationId = null; pausedAt = null; clearTimer(); current = operation; lastResult = operation;
    const results = operation.results || [];
    const available = results.filter(item => item.reachable === true).length;
    setMessage(`Проверка завершена · ${available} из 18 измерений доступны${results.length < 18 ? ` · получено ${results.length} результатов` : ''}.`, available === 18 ? 'fresh' : 'stale');
  }

  function schedule(delay = pollMs) {
    clearTimer();
    if (operationId && active()) timer = setTimeout(poll, delay);
  }

  async function poll() {
    if (!operationId || inFlight || !active()) return;
    if (Date.now() >= deadline) {
      operationId = null; clearTimer();
      setMessage('Время ожидания истекло. Серверная операция могла продолжиться; повторный запуск — только вручную.', 'stale');
      return;
    }
    inFlight = true;
    try {
      const response = await fetcher(`/api/v1/tv/diagnostics/${operationId}`, {cache:'no-store'});
      if (response.status === 404) {
        operationId = null; clearTimer(); current = null;
        setMessage('Операция не найдена, возможно, backend перезапущен. При необходимости запустите новую проверку.', 'error');
        return;
      }
      if (!response.ok) throw new Error('api');
      const operation = await response.json();
      if (operation.state === 'finished') finish(operation);
      else if (operation.state === 'running') {
        current = operation;
        setMessage(`Проверка выполняется · получено ${operation.results?.length || 0} из 18 измерений.`, 'stale');
      } else throw new Error('state');
    } catch { setMessage('Связь с API временно потеряна. Повторим чтение операции без нового запуска.', 'error'); }
    finally { inFlight = false; schedule(); }
  }

  async function start() {
    if (starting || operationId || isBlocked()) return;
    starting = true; current = null; setMessage('Запускаем проверку…', 'stale');
    try {
      const response = await fetcher('/api/v1/tv/diagnostics', {method:'POST', headers:{'X-LG-TV-Action':'1'}});
      if (response.status === 409) {
        setMessage('Другая активная сетевая операция выполняется (возможно, Speed Test). Повторите запуск позже.', 'stale');
        return;
      }
      if (response.status !== 200 && response.status !== 202) throw new Error('api');
      const operation = await response.json();
      if (operation.state === 'finished') finish(operation);
      else if (operation.state === 'running' && /^[a-f0-9]{32}$/.test(operation.id)) {
        operationId = operation.id; deadline = Date.now() + waitMs; pausedAt = null; current = operation;
        setMessage(`Проверка выполняется · получено ${operation.results?.length || 0} из 18 измерений.`, 'stale');
        schedule(0);
      } else throw new Error('state');
    } catch { setMessage('Не удалось запустить проверку. Повторный запуск — только вручную.', 'error'); }
    finally { starting = false; render(); }
  }

  function sync() {
    if (!active()) {
      if (operationId && pausedAt === null) pausedAt = Date.now();
      clearTimer(); return;
    }
    if (pausedAt !== null) { deadline += Date.now() - pausedAt; pausedAt = null; }
    schedule(0);
  }
  render();
  return {start, sync, snapshot:() => ({operationId, starting, inFlight, current, lastResult, message})};
}
