# Observability Dashboard

Zero dependencies (Node.js 14+). All numbers come from real requests measured as they finish. Nothing is simulated or hardcoded.

## Option A: Node/Express app (1 line)

Copy this folder into your project, then at the top of your server file, **before your routes**:

```js
const obs = require('./observability');
obs.attach(app);
```

Open `http://localhost:<your-port>/observability`

## Option B: any other stack (Python, Java, PHP, React dev server, etc.)

```bash
node observability/proxy.js <yourAppPort> [proxyPort]
# example: node observability/proxy.js 5000 8080
```

Use the app through `http://localhost:8080` and open `http://localhost:8080/observability`.
(Websocket upgrades are not proxied.)

## What it shows

| Requirement | Where |
|---|---|
| Requests per minute | "Requests / min" card (rolling 60s) and per-minute bar chart (30 min) |
| Failed requests and error rate | Failed + error-rate cards (last 5 min), red bars in chart. Failed = HTTP status ≥ 400 |
| Average latency and P95 | Latency cards (last 5 min) and avg/p95 line chart |
| Active users/devices | Unique IP + User-Agent seen in the last 5 min (send an `x-user-id` header to use real user ids) |
| Extras | Top routes, live request log, SSE live updates every 1s, uptime |

JSON endpoint for judges or scripts: `/observability/api/metrics`

## Config (env vars)

- `ERROR_FROM=500` count only 5xx as failures (default 400)
- `ACTIVE_WINDOW_MS=60000` change the active-user window (default 300000)

## Notes

- Metrics are in memory (1 hour retained) and reset when the server restarts.
- Requests to `/observability/*` are not counted, so the dashboard never inflates your numbers.
- For the demo, open the dashboard in one tab and use your app in another. Each action shows up in the log within a second.
