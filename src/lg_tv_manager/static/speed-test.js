import {routeState} from './diagnostics.js';

const sources = [['server_direct', 'Сервер · Direct'], ['server_vpn', 'Сервер · SOCKS5'], ['tv', 'Телевизор']];
const errors = {
  tv_unavailable:'Телевизор недоступен', ssh_unavailable:'SSH недоступен',
  controller_unavailable:'VPN Controller недоступен', proxy_unavailable:'SOCKS5 недоступен',
  dns_error:'Ошибка DNS', tcp_error:'Ошибка TCP', tls_error:'Ошибка TLS',
  timeout:'Превышено время ожидания', size_exceeded:'Превышен объём ответа',
  invalid_response:'Некорректный ответ', execution_error:'Ошибка выполнения',
  unsupported_command:'Команда не поддерживается', internal_error:'Внутренняя ошибка',
};
const byId = id => document.getElementById(id);
const node = (tag, text, className) => {
  const item = document.createElement(tag); item.textContent = text;
  if (className) item.className = className;
  return item;
};
const number = value => new Intl.NumberFormat('ru-RU', {maximumFractionDigits:2}).format(value);
const bytes = value => value == null ? '—' : `${number(value / 1_000_000)} МБ`;
const ms = value => value == null ? '—' : `${number(value)} мс`;
const mbps = value => value == null ? '—' : `${number(value)} Мбит/с`;
const time = value => value ? new Date(value).toLocaleString('ru-RU', {dateStyle:'short', timeStyle:'medium'}) : '—';
const modeName = mode => mode === 'extended' ? 'Расширенный' : 'Быстрый';
const errorName = code => code == null ? '—' : errors[code] || 'Неизвестная ошибка';
const validSpeed = item => item?.status === 'success' && item.downloaded_bytes === item.requested_bytes &&
  item.http_status === 200 && Number.isFinite(item.average_mbps) && item.average_mbps >= 0;

function renderResults(operation, previous, interrupted) {
  const existing = new Set(Array.from(byId('speed-results').querySelectorAll?.('details[open]') || [], item => item.dataset.source));
  byId('speed-empty').hidden = true; byId('speed-results').hidden = false;
  byId('speed-result-label').textContent = previous ? 'Предыдущий результат' : interrupted ? 'Полученные результаты · завершение теста не подтверждено' :
    operation.state === 'running' ? 'Промежуточные результаты' : 'Результаты последнего теста';
  byId('speed-mode').textContent = `Режим: ${modeName(operation.mode)}`;
  const items = new Map((operation.results || []).map(item => [item.source, item]));
  const count = items.size;
  byId('speed-progress').textContent = `${count} из 3 измерений получено`;
  byId('speed-progress-bar').style.width = `${count / 3 * 100}%`;
  const scale = Math.max(0, ...Array.from(items.values()).filter(validSpeed).map(item => item.average_mbps));
  const list = byId('speed-sources'); list.replaceChildren();
  sources.forEach(([source, name], index) => {
    const item = items.get(source);
    const state = item ? item.status === 'success' && validSpeed(item) ? 'Завершено' : 'Ошибка' :
      operation.state === 'running' && !interrupted && index === count ? 'Измерение' : 'Ожидание';
    const card = node('article', '', 'card speed-card');
    const heading = node('div', '', 'speed-card-heading');
    heading.append(node('h4', name), node('span', state, `speed-state ${state === 'Завершено' ? 'online' : state === 'Ошибка' ? 'offline' : ''}`));
    card.append(heading);
    card.append(node('strong', validSpeed(item) ? mbps(item.average_mbps) : item ? 'Скорость недоступна' : '—', 'speed-value'));
    const track = node('div', '', 'speed-bar');
    const fill = node('span', ''); fill.style.width = validSpeed(item) && scale > 0 ? `${item.average_mbps / scale * 100}%` : '0%';
    track.append(fill); card.append(track);
    if (item) {
      card.append(node('p', item.status === 'success' && validSpeed(item) ? 'Успешная загрузка' :
        `Неуспешная или неполная загрузка${item.error ? ` · ${errorName(item.error)}` : ''}`, 'speed-outcome'));
      const details = node('details', '', 'speed-detail'); details.dataset.source = source; details.open = existing.has(source);
      details.append(node('summary', 'Подробности'));
      const fields = node('dl', '', 'detail-list diagnostics-fields');
      for (const [label, value] of [
        ['Результат', item.status === 'success' && validSpeed(item) ? 'Успешно' : 'Ошибка'],
        ['Запрошено', bytes(item.requested_bytes)], ['Получено', bytes(item.downloaded_bytes)],
        ['HTTP-статус', item.http_status == null ? '—' : String(item.http_status)],
        ['Полное время', ms(item.total_ms)], ['TTFB', ms(item.ttfb_ms)],
        ['Средняя скорость', validSpeed(item) ? mbps(item.average_mbps) : '—'],
        ['Скорость передачи, приблизительно', validSpeed(item) ? mbps(item.transfer_mbps) : '—'],
        ['Дата-центр Cloudflare', item.colo ?? '—'],
        ['Код ошибки', item.error ?? '—'], ['Ошибка', errorName(item.error)],
      ]) fields.append(node('dt', label), node('dd', value));
      details.append(fields); card.append(details);
    }
    list.append(card);
  });
  const route = operation.state === 'running' ?
    {text:'Согласованность маршрутизации будет определена после завершения теста.', className:'stale'} : routeState(operation.route_consistent);
  const routeNode = byId('speed-route'); routeNode.className = `notice diagnostics-route ${route.className}`; routeNode.textContent = route.text;
}

export function createSpeedTest({isActive, isBlocked = () => false, onChange = () => {}, fetcher = fetch, pollMs = 2000, waitMs = 270000} = {}) {
  let operationId = null, current = null, lastResult = null, starting = false, inFlight = false;
  let deadline = 0, pausedAt = null, timer = null, message = 'Тест скорости ещё не запускался.', tone = '';
  const active = () => isActive?.() === true;
  const clearTimer = () => { clearTimeout(timer); timer = null; };
  const setMessage = (value, className = '') => { message = value; tone = className; render(); };
  const busy = () => starting || operationId !== null;

  function render() {
    for (const mode of ['quick', 'extended']) byId(`speed-${mode}`).disabled = busy() || isBlocked();
    onChange();
    const notice = byId('speed-state'); notice.className = `notice ${tone}`; notice.textContent = message;
    const completed = current?.state === 'finished' ? current : lastResult;
    const meta = byId('speed-meta'); meta.hidden = !completed;
    if (completed) {
      const duration = Date.parse(completed.finished_at) - Date.parse(completed.started_at);
      meta.textContent = `Последний завершённый тест: ${time(completed.finished_at)} · Продолжительность: ${Number.isFinite(duration) && duration >= 0 ? number(duration / 1000) + ' с' : '—'}`;
    }
    const displayed = current?.results?.length || current?.state === 'finished' ? current : lastResult;
    if (displayed) renderResults(displayed, displayed !== current, displayed === current && current.state === 'running' && !operationId);
    else { byId('speed-results').hidden = true; byId('speed-empty').hidden = false; }
  }

  function finish(operation) {
    operationId = null; pausedAt = null; clearTimer(); current = operation; lastResult = operation;
    const good = (operation.results || []).filter(validSpeed).length;
    setMessage(`Тест завершён · ${good} из 3 измерений успешны.`, good === 3 ? 'fresh' : 'stale');
  }
  function schedule(delay = pollMs) { clearTimer(); if (operationId && active()) timer = setTimeout(poll, delay); }
  async function poll() {
    if (!operationId || inFlight || !active()) return;
    if (Date.now() >= deadline) {
      operationId = null; clearTimer();
      setMessage('Время ожидания истекло. Серверный тест мог продолжиться; повторный запуск — только вручную.', 'stale');
      return;
    }
    inFlight = true;
    try {
      const response = await fetcher(`/api/v1/tv/speed-test/${operationId}`, {cache:'no-store'});
      if (response.status === 404) {
        operationId = null; current = null; clearTimer();
        setMessage('Операция не найдена, возможно, backend перезапущен. При необходимости запустите тест вручную.', 'error'); return;
      }
      if (!response.ok) throw new Error('api');
      const operation = await response.json();
      if (operation.state === 'finished') finish(operation);
      else if (operation.state === 'running') {
        current = operation; setMessage(`Тест выполняется · получено ${operation.results?.length || 0} из 3 измерений.`, 'stale');
      } else throw new Error('state');
    } catch { setMessage('Связь с API временно потеряна. Повторим чтение операции без нового запуска.', 'error'); }
    finally { inFlight = false; schedule(); }
  }
  async function start(mode) {
    if (!['quick', 'extended'].includes(mode) || busy() || isBlocked()) return;
    starting = true; current = null; setMessage('Запускаем тест…', 'stale');
    try {
      const response = await fetcher('/api/v1/tv/speed-test', {
        method:'POST', headers:{'X-LG-TV-Action':'1', 'Content-Type':'application/json'}, body:JSON.stringify({mode}),
      });
      if (response.status === 409) {
        setMessage('Другая сетевая операция или другой режим теста уже выполняется. Повторите запуск позже.', 'stale'); return;
      }
      if (response.status !== 200 && response.status !== 202) throw new Error('api');
      const operation = await response.json();
      if (operation.state === 'finished') finish(operation);
      else if (operation.state === 'running' && /^[a-f0-9]{32}$/.test(operation.id)) {
        operationId = operation.id; deadline = Date.now() + waitMs; pausedAt = null; current = operation;
        setMessage(`Тест выполняется · получено ${operation.results?.length || 0} из 3 измерений.`, 'stale'); schedule(0);
      } else throw new Error('state');
    } catch { setMessage('Не удалось запустить тест. Повторный запуск — только вручную.', 'error'); }
    finally { starting = false; render(); }
  }
  function sync() {
    if (!active()) { if (operationId && pausedAt === null) pausedAt = Date.now(); clearTimer(); return; }
    if (pausedAt !== null) { deadline += Date.now() - pausedAt; pausedAt = null; }
    schedule(0);
  }
  render();
  return {start, sync, snapshot:() => ({operationId, starting, inFlight, current, lastResult, message})};
}
