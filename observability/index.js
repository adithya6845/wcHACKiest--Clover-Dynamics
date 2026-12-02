/**
 * Observability module: zero dependencies (Node core only).
 * Every metric comes from real requests passing through track() or POST /observability/event.
 *
 *   Express:   const obs = require('./observability'); obs.attach(app);
 *   Any stack: node observability/proxy.js <appPort> <proxyPort>
 */
const fs = require('fs');
const path = require('path');

const MOUNT = '/observability';
const KEEP_MS = 60 * 60 * 1000;                         // keep 1 hour of events
const ACTIVE_MS = +process.env.ACTIVE_WINDOW_MS || 5 * 60 * 1000;
const ERROR_FROM = +process.env.ERROR_FROM || 400;      // status >= this counts as failed
const MAX_EVENTS = 100000;

const events = [];            // {t, method, path, route, action, status, ms, client}
const clients = new Map();    // clientId -> last seen
const labels = {};            // route/method+path -> friendly action name
let totalReq = 0, totalErr = 0;
const startedAt = Date.now();

function label(map) {
  if (map && typeof map === 'object') {
    Object.assign(labels, map);
  }
}

function resolveAction(method, p, route, explicitAction) {
  if (explicitAction) return explicitAction;
  const key = `${method} ${p}`;
  return labels[key] || labels[p] || labels[route] || p;
}

function clientId(req) {
  const ip = String(req.headers['x-forwarded-for'] || (req.socket && req.socket.remoteAddress) || '?').split(',')[0].trim();
  return req.headers['x-user-id'] || ip + '|' + (req.headers['user-agent'] || '');
}

const sse = new Set();
let timer = null;
let pushPending = false;

function broadcastNow() {
  if (!sse.size || pushPending) return;
  pushPending = true;
  setTimeout(() => {
    pushPending = false;
    if (!sse.size) return;
    const msg = 'data: ' + JSON.stringify(snapshot()) + '\n\n';
    for (const r of sse) {
      try { r.write(msg); } catch (_) { sse.delete(r); }
    }
  }, 50);
}

function record(e) {
  events.push(e);
  totalReq++;
  if (e.status >= ERROR_FROM) totalErr++;
  clients.set(e.client, e.t);
  if (events.length > MAX_EVENTS) events.splice(0, events.length - MAX_EVENTS);
  broadcastNow();
}

/** Attach to a request/response pair; records one event when it completes. */
function track(req, res) {
  const start = process.hrtime.bigint();
  let done = false;
  const fin = () => {
    if (done) return;
    done = true;
    const ms = Number(process.hrtime.bigint() - start) / 1e6;
    const p = (req.originalUrl || req.url).split('?')[0];
    const route = req.route && req.route.path ? (req.baseUrl || '') + req.route.path : p;
    const status = res.writableFinished ? res.statusCode : 499;
    let action = resolveAction(req.method, p, route);
    if (status >= ERROR_FROM) {
      action = status === 400 || status === 422 ? `Invalid input (${action})` : `${action} (HTTP ${status})`;
    }
    record({
      t: Date.now(),
      method: req.method,
      path: p,
      route,
      action,
      status,
      ms,
      client: clientId(req),
    });
  };
  res.on('finish', fin);
  res.on('close', fin);
}

const pct = (sorted, q) => (sorted.length ? sorted[Math.max(0, Math.ceil(q * sorted.length) - 1)] : 0);
const avg = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0);
const r2 = (x) => Math.round(x * 100) / 100;

function snapshot() {
  const now = Date.now();
  const cut = now - KEEP_MS;
  let i0 = 0;
  while (i0 < events.length && events[i0].t < cut) i0++;
  if (i0) events.splice(0, i0);
  for (const [k, t] of clients) if (now - t > ACTIVE_MS * 2) clients.delete(k);

  const N = 30, base = Math.floor(now / 60000) * 60000 - (N - 1) * 60000;
  const buckets = Array.from({ length: N }, (_, i) => ({ t: base + i * 60000, n: 0, err: 0, l: [] }));
  const routes = new Map();
  const l5 = [];
  let n60 = 0, n5 = 0, e5 = 0;

  for (const e of events) {
    const failed = e.status >= ERROR_FROM;
    const r = routes.get(e.route) || { route: e.route, n: 0, err: 0, sum: 0 };
    r.n++; r.sum += e.ms; if (failed) r.err++;
    routes.set(e.route, r);
    if (e.t >= base) {
      const b = buckets[Math.min(N - 1, Math.floor((e.t - base) / 60000))];
      b.n++; b.l.push(e.ms); if (failed) b.err++;
    }
    if (now - e.t <= 60000) n60++;
    if (now - e.t <= 300000) { n5++; l5.push(e.ms); if (failed) e5++; }
  }
  l5.sort((a, b) => a - b);

  let active = 0, active1m = 0;
  for (const t of clients.values()) { if (now - t <= ACTIVE_MS) active++; if (now - t <= 60000) active1m++; }

  return {
    now, startedAt, errorFrom: ERROR_FROM, activeWindowMs: ACTIVE_MS,
    totals: { requests: totalReq, errors: totalErr },
    rpm: n60,
    last5m: { requests: n5, errors: e5, errorRate: n5 ? r2((e5 / n5) * 100) : 0, avg: r2(avg(l5)), p95: r2(pct(l5, 0.95)) },
    active, active1m,
    series: buckets.map((b) => {
      const s = b.l.slice().sort((x, y) => x - y);
      return { t: b.t, n: b.n, err: b.err, avg: r2(avg(s)), p95: r2(pct(s, 0.95)) };
    }),
    routes: [...routes.values()].sort((a, b) => b.n - a.n).slice(0, 10)
      .map((r) => ({ route: r.route, n: r.n, err: r.err, avg: r2(r.sum / r.n) })),
    logs: events.slice(-200).reverse().map((e) => ({
      t: e.t,
      action: e.action || resolveAction(e.method, e.path, e.route),
      method: e.method,
      path: e.path,
      status: e.status,
      ms: r2(e.ms),
    })),
  };
}

function pump() {
  if (timer || !sse.size) return;
  timer = setInterval(() => {
    if (!sse.size) { clearInterval(timer); timer = null; return; }
    const msg = 'data: ' + JSON.stringify(snapshot()) + '\n\n';
    for (const r of sse) {
      try { r.write(msg); } catch (_) { sse.delete(r); }
    }
  }, 1000);
}

/** Returns true if the request was for the observability endpoints (and has been answered). */
function handle(req, res) {
  const url = (req.url || '').split('?')[0].replace(/\/+$/, '');
  if (url !== MOUNT && !url.startsWith(MOUNT + '/')) return false;
  const sub = url.slice(MOUNT.length);

  if (sub === '/event' && req.method === 'POST') {
    let raw = '';
    req.on('data', (chunk) => { if (raw.length < 16384) raw += chunk; });
    req.on('end', () => {
      let body = {};
      try { body = JSON.parse(raw || '{}'); } catch (_) {}
      const action = String(body.action || '').trim();
      if (!action) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ ok: false, error: 'action is required' }));
        return;
      }
      const evPath = String(body.path || '/ui/event');
      const status = Number(body.status) || 200;
      const ms = Number(body.ms) || 1;
      record({
        t: Date.now(),
        method: 'UI',
        path: evPath,
        route: evPath,
        action,
        status,
        ms,
        client: clientId(req),
      });
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify({ ok: true, action }));
    });
    return true;
  }

  if (sub === '/api/metrics') {
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    res.end(JSON.stringify(snapshot()));
  } else if (sub === '/stream') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    res.write('data: ' + JSON.stringify(snapshot()) + '\n\n');
    sse.add(res);
    req.on('close', () => sse.delete(res));
    pump();
  } else {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(fs.readFileSync(path.join(__dirname, 'dashboard.html')));
  }
  return true;
}

function middleware(req, res, next) {
  if (handle(req, res)) return;
  track(req, res);
  next();
}

function attach(app) {
  app.use(middleware);
  console.log(`[observability] dashboard at ${MOUNT}`);
}

module.exports = { attach, middleware, handle, track, snapshot, label };
