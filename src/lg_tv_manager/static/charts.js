const NS = 'http://www.w3.org/2000/svg';

function svgNode(tag, attributes = {}) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
  return node;
}

export function lineSegments(points, valueAt, now, retentionMs, gapMs) {
  const start = now - retentionMs;
  const segments = [];
  let segment = [];
  let previousTime = null;
  for (const point of points) {
    const time = Date.parse(point.timestamp);
    const value = point.state === 'online' ? valueAt(point) : null;
    if (!Number.isFinite(time) || time < start || time > now || !Number.isFinite(value)) {
      if (segment.length) segments.push(segment);
      segment = [];
      previousTime = null;
      continue;
    }
    if (previousTime !== null && time - previousTime > gapMs) {
      if (segment.length) segments.push(segment);
      segment = [];
    }
    segment.push({time, value});
    previousTime = time;
  }
  if (segment.length) segments.push(segment);
  return segments;
}

export function renderChart(element, points, valueAt, {label, now, retentionMs, gapMs, ceiling, alternate = false}) {
  const segments = lineSegments(points, valueAt, now, retentionMs, gapMs);
  element.replaceChildren();
  if (!segments.length) {
    const empty = document.createElement('p');
    empty.className = 'chart-empty';
    empty.textContent = 'За этот период данных нет';
    element.append(empty);
    return;
  }
  const width = 360, height = 180, left = 38, right = 10, top = 12, bottom = 29;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const values = segments.flat().map(item => item.value);
  const maximum = Math.max(ceiling || 0, ...values, 1);
  const x = time => left + ((time - (now - retentionMs)) / retentionMs) * plotWidth;
  const y = value => top + (1 - value / maximum) * plotHeight;
  const chart = svgNode('svg', {viewBox:`0 0 ${width} ${height}`, role:'img', 'aria-label':label, preserveAspectRatio:'xMidYMid meet'});
  const title = svgNode('title'); title.textContent = label; chart.append(title);
  for (const fraction of [0, .5, 1]) {
    const ordinate = y(maximum * fraction);
    chart.append(svgNode('line', {x1:left, y1:ordinate, x2:width-right, y2:ordinate, class:'grid-line'}));
    const text = svgNode('text', {x:left-7, y:ordinate+4, 'text-anchor':'end', class:'axis-label'});
    text.textContent = String(Math.round(maximum * fraction));
    chart.append(text);
  }
  for (const [position, date] of [[left, now-retentionMs], [width-right, now]]) {
    const text = svgNode('text', {x:position, y:height-4, 'text-anchor':position === left ? 'start' : 'end', class:'axis-label'});
    text.textContent = new Date(date).toLocaleTimeString('ru-RU', {hour:'2-digit', minute:'2-digit'});
    chart.append(text);
  }
  for (const segment of segments) {
    if (segment.length === 1) {
      chart.append(svgNode('circle', {cx:x(segment[0].time), cy:y(segment[0].value), r:3.5, fill:alternate ? '#f2c56f' : '#a99aff'}));
    } else {
      const pointsText = segment.map(item => `${x(item.time).toFixed(2)},${y(item.value).toFixed(2)}`).join(' ');
      chart.append(svgNode('polyline', {points:pointsText, class:alternate ? 'series series-alt' : 'series'}));
    }
  }
  element.append(chart);
}

export function renderTrafficChart(element, points, {now, retentionMs, gapMs}) {
  const series = [
    {key:'rx_bytes_per_second', name:'RX', className:'series'},
    {key:'tx_bytes_per_second', name:'TX', className:'series series-alt'},
  ].map(item => ({...item, segments:lineSegments(points, point => {
    const value = point.network?.[item.key];
    return value == null ? null : value * 8 / 1000000;
  }, now, retentionMs, gapMs)}));
  element.replaceChildren();
  if (series.every(item => !item.segments.length)) {
    const empty = document.createElement('p'); empty.className = 'chart-empty';
    empty.textContent = 'За последние 30 минут данных нет'; element.append(empty); return;
  }
  const compact = element.clientWidth > 0 && element.clientWidth < 500;
  const width = compact ? 360 : 720, height = compact ? 220 : 260;
  const left = compact ? 46 : 60, right = 12, top = 16, bottom = 34;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const maximum = Math.max(0.1, ...series.flatMap(item => item.segments.flatMap(segment => segment.map(point => point.value))));
  const tick = value => new Intl.NumberFormat('ru-RU', {maximumFractionDigits:maximum < 1 ? 2 : maximum < 10 ? 1 : 0}).format(value);
  const x = time => left + ((time - (now - retentionMs)) / retentionMs) * plotWidth;
  const y = value => top + (1 - value / maximum) * plotHeight;
  const chart = svgNode('svg', {viewBox:`0 0 ${width} ${height}`, role:'img', 'aria-label':'Сетевой трафик RX и TX за последние 30 минут, Мбит/с', preserveAspectRatio:'xMidYMid meet'});
  const title = svgNode('title'); title.textContent = 'RX и TX, Мбит/с, последние 30 минут'; chart.append(title);
  for (const fraction of [0, .5, 1]) {
    const ordinate = y(maximum * fraction);
    chart.append(svgNode('line', {x1:left, y1:ordinate, x2:width-right, y2:ordinate, class:'grid-line'}));
    const label = svgNode('text', {x:left-7, y:ordinate+4, 'text-anchor':'end', class:'axis-label'});
    label.textContent = tick(maximum * fraction); chart.append(label);
  }
  for (const [position, date] of [[left, now-retentionMs], [width-right, now]]) {
    const label = svgNode('text', {x:position, y:height-4, 'text-anchor':position === left ? 'start' : 'end', class:'axis-label'});
    label.textContent = new Date(date).toLocaleTimeString('ru-RU', {hour:'2-digit', minute:'2-digit'}); chart.append(label);
  }
  for (const item of series) for (const segment of item.segments) {
    if (segment.length === 1) {
      chart.append(svgNode('circle', {cx:x(segment[0].time), cy:y(segment[0].value), r:3.5, class:item.name === 'RX' ? 'point-rx' : 'point-tx'}));
    } else {
      chart.append(svgNode('polyline', {points:segment.map(point => `${x(point.time).toFixed(2)},${y(point.value).toFixed(2)}`).join(' '), class:item.className}));
    }
  }
  element.append(chart);
}
