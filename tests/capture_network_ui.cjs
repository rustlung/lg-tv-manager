/* Capture the local fixture with a real emulated viewport through Chrome DevTools. */
const fs = require('node:fs');

const [widthArg, output] = process.argv.slice(2);
const width = Number(widthArg);
if (![390, 1440].includes(width) || !output) throw new Error('Usage: node capture_network_ui.cjs 390|1440 output.png');

(async () => {
  const targets = await (await fetch('http://127.0.0.1:18766/json/list')).json();
  const target = targets.find(item => item.type === 'page');
  if (!target) throw new Error('No Chrome page target');
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once:true});
    socket.addEventListener('error', reject, {once:true});
  });
  let id = 0;
  const pending = new Map();
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (!pending.has(message.id)) return;
    const {resolve, reject} = pending.get(message.id); pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message)); else resolve(message.result);
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const next = ++id; pending.set(next, {resolve, reject});
    socket.send(JSON.stringify({id:next, method, params}));
  });
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height:width === 390 ? 1900 : 1400, deviceScaleFactor:1, mobile:width === 390});
  await send('Page.navigate', {url:'http://127.0.0.1:18765/network'});
  await new Promise(resolve => setTimeout(resolve, 2200));
  const initial = await send('Runtime.evaluate', {expression:'JSON.stringify({empty:!document.querySelector("#diagnostics-empty").hidden, speedEmpty:!document.querySelector("#speed-empty").hidden, checkEnabled:!document.querySelector("#diagnostics-check").disabled})', returnByValue:true});
  await send('Runtime.evaluate', {expression:'document.querySelector("#diagnostics-check").click()'});
  const duringDiagnostics = await send('Runtime.evaluate', {expression:'JSON.stringify({quickDisabled:document.querySelector("#speed-quick").disabled, extendedDisabled:document.querySelector("#speed-extended").disabled})', returnByValue:true});
  await new Promise(resolve => setTimeout(resolve, 5000));
  await send('Runtime.evaluate', {expression:'document.querySelector("#diagnostics-https-body tr:nth-child(3) td:first-of-type details summary").click()'});
  const favicon = await send('Runtime.evaluate', {expression:'fetch(document.querySelector("link[rel=icon]").href).then(r => r.ok && r.headers.get("content-type").includes("svg"))', awaitPromise:true, returnByValue:true});
  await send('Runtime.evaluate', {expression:'document.querySelector("#speed-quick").click()'});
  const duringSpeed = await send('Runtime.evaluate', {expression:'JSON.stringify({quickDisabled:document.querySelector("#speed-quick").disabled, extendedDisabled:document.querySelector("#speed-extended").disabled, diagnosticsDisabled:document.querySelector("#diagnostics-check").disabled})', returnByValue:true});
  await new Promise(resolve => setTimeout(resolve, 7000));
  const dimensions = await send('Runtime.evaluate', {expression:'JSON.stringify({width:innerWidth, scrollWidth:document.documentElement.scrollWidth, active:document.querySelector(".nav-item.active")?.dataset.tab, rxLines:document.querySelectorAll("#chart-network-traffic polyline.series:not(.series-alt)").length, txLines:document.querySelectorAll("#chart-network-traffic polyline.series-alt").length, points:document.querySelectorAll("#chart-network-traffic circle").length, diagnostics:document.querySelectorAll("#diagnostics-results details").length, finished:document.querySelector("#diagnostics-state").textContent.includes("завершена"), routeChanged:document.querySelector("#diagnostics-route").textContent.includes("менялась"), twitch401:document.querySelector("#diagnostics-https-body tr:nth-child(3) td:first-of-type").textContent.includes("HTTP 401"), expanded:document.querySelector("#diagnostics-https-body tr:nth-child(3) td:first-of-type details").open, passiveRx:document.querySelector("#network-rx-value").textContent, speedFinished:document.querySelector("#speed-state").textContent.includes("завершён"), speedSources:document.querySelectorAll("#speed-sources .speed-card").length, speedProgress:document.querySelector("#speed-progress").textContent, speedValues:[...document.querySelectorAll("#speed-sources .speed-value")].map(n => n.textContent), speedRoute:document.querySelector("#speed-route").textContent, favicon:' + favicon.result.value + '})', returnByValue:true});
  console.log(JSON.stringify({initial:JSON.parse(initial.result.value), duringDiagnostics:JSON.parse(duringDiagnostics.result.value), duringSpeed:JSON.parse(duringSpeed.result.value), ...JSON.parse(dimensions.result.value)}));
  const metrics = await send('Page.getLayoutMetrics');
  const screenshot = await send('Page.captureScreenshot', {format:'png', captureBeyondViewport:true, clip:{x:0, y:0, width, height:metrics.cssContentSize.height, scale:1}});
  fs.writeFileSync(output, Buffer.from(screenshot.data, 'base64'));
  socket.close();
})().catch(error => { console.error(error); process.exitCode = 1; });
