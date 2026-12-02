/**
 * Stack-agnostic mode: sits in front of FastAPI (or any backend)
 * and measures every request that passes through it.
 *
 *   node observability/proxy.js <appPort> [proxyPort]
 *   e.g. node observability/proxy.js 8081 8080 -> use http://localhost:8080 and /observability
 */
const http = require('http');
const obs = require('./index');

const target = +process.argv[2] || 8081;
const listen = +process.argv[3] || +(process.env.PORT || 8080);

obs.label({
  '/': 'Dashboard loaded',
  '/api/kpis': 'KPIs fetched',
  '/api/kpis/refresh': 'KPIs refreshed',
  '/api/kpis/summary': 'KPI summary fetched',
  '/api/sales': 'Sales analytics loaded',
  '/api/products': 'Products catalog loaded',
  '/api/customers': 'Customers list loaded',
  '/api/suppliers': 'Suppliers list loaded',
  '/api/inventory': 'Inventory levels loaded',
  '/api/expenses': 'Expenses loaded',
  '/api/pending-payments': 'Pending payments loaded',
  '/api/purchase-orders': 'Purchase orders loaded',
  '/api/employees': 'Employees loaded',
  '/api/pricing/model-info': 'Pricing ML model info fetched',
  '/api/pricing/recommend': 'Pricing recommendation computed',
  '/api/pricing/simulate': 'Price calculated',
  '/api/pricing/approve': 'Recommended price approved',
  '/api/pricing-advisor': 'Pricing Advisor queried',
  '/api/growth-advisor': 'Growth Agent queried',
  '/api/chat': 'AI Business Advisor chat',
  '/api/fraud-guard/analyze': 'Fraud Guard email analyzed',
  '/api/fraud-guard/fetch-email': 'Fraud Guard scam email loaded',
  '/api/collections/receivables': 'Collections receivables loaded',
  '/api/collections/call': 'Meera collection call started',
  '/api/collections/verify': 'Payment claim verified',
  '/api/collections/reject-claim': 'Payment claim rejected',
  '/api/collections/email-reminder': 'Collection email reminder sent',
  '/api/bolna/call': 'Meera voice call triggered',
  '/api/bolna/advisor/call': 'Kavya advisor call triggered',
  '/api/bolna/supplier/call': 'Aarav supplier call triggered',
  '/api/bolna/ledger/call': 'Priya ledger call triggered',
  '/api/bolna/open-calls-excel': 'Collections Calls Excel synced',
  '/api/bolna/download-calls-excel': 'Calls Excel downloaded',
  '/api/bolna/translate-transcript': 'Call transcript translated',
  '/calls-excel': 'Calls Excel viewer opened',
  '/api/ledger': 'Ledger entry recorded',
  '/api/ledger/recent': 'Recent ledger entries loaded',
  '/api/ledger/voice-entry': 'Voice ledger entry parsed',
  '/api/gnani/stt': 'Gnani speech-to-text transcribed',
  '/mcp': 'MCP tool/protocol request',
});

const QUIET_POLL_PREFIXES = [
  '/api/pending-payments',
  '/api/bolna/call/',
  '/api/collections/status/',
  '/api/ledger/recent',
];

function isBackgroundPoll(req) {
  if (req.method !== 'GET') return false;
  const p = (req.url || '').split('?')[0];
  return QUIET_POLL_PREFIXES.some((prefix) => p.startsWith(prefix));
}

http.createServer((req, res) => {
  if (obs.handle(req, res)) return;       // dashboard & /observability/event routes
  if (!isBackgroundPoll(req)) {
    obs.track(req, res);                  // real metrics for user & API actions (skip noisy 3s background polls)
  }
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
