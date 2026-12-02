/**
 * Stack-agnostic mode: sits in front of ANY web app (Flask, Django, Spring, PHP, Next.js...)
 * and measures every request that passes through it.
 *
 *   node observability/proxy.js <appPort> [proxyPort]
 *   e.g. node observability/proxy.js 3000 8080   -> use http://localhost:8080 and /observability
 */
const http = require('http');
const obs = require('./index');

const target = +process.argv[2] || 3000;
const listen = +process.argv[3] || 8080;

http.createServer((req, res) => {
  if (obs.handle(req, res)) return;       // dashboard routes
  obs.track(req, res);                    // real metrics for everything else
  const up = http.request(
    { host: '127.0.0.1', port: target, path: req.url, method: req.method, headers: req.headers },
    (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); }
  );
  up.on('error', () => { if (!res.headersSent) res.writeHead(502); res.end('Bad gateway: app not reachable'); });
  req.pipe(up);
}).listen(listen, () => {
  console.log(`[observability] proxy :${listen} -> app :${target}`);
  console.log(`[observability] dashboard: http://localhost:${listen}/observability`);
});
