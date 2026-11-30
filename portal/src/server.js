'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { getPortalConfig } = require('./services');
const { runAllProbes } = require('./prober');

const PORT = Number(process.env.PORTAL_INTERNAL_PORT || 8888);
const PUBLIC_DIR = path.join(__dirname, '..', 'public');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

const config = getPortalConfig();
let latestHealth = null;
let probeInFlight = null;

async function refreshHealth(force = false) {
  if (probeInFlight) return probeInFlight;
  if (!force && latestHealth && Date.now() - Date.parse(latestHealth.checkedAt) < 2000) {
    return latestHealth;
  }
  probeInFlight = runAllProbes(config)
    .then((res) => {
      latestHealth = res;
      return res;
    })
    .finally(() => {
      probeInFlight = null;
    });
  return probeInFlight;
}

// Kick off initial probe and schedule periodic background refresh
refreshHealth(true).catch((err) => console.error('[portal] Initial health probe error:', err));
const pollInterval = Math.max(5000, config.app.pollIntervalMs || 15000);
setInterval(() => {
  refreshHealth(true).catch((err) => console.error('[portal] Background health probe error:', err));
}, pollInterval);

function sendJson(res, statusCode, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

function sanitizeConfigForClient(cfg) {
  return {
    app: cfg.app,
    categories: cfg.categories,
    services: cfg.services.map(({ probe, ...rest }) => ({
      ...rest,
      probeType: probe ? probe.type : 'none',
    })),
    tunnels: cfg.tunnels.map(({ probe, ...rest }) => rest),
  };
}

function serveStatic(reqPath, res) {
  const cleanPath = reqPath === '/' ? '/index.html' : reqPath;
  const resolved = path.normalize(path.join(PUBLIC_DIR, cleanPath));
  if (!resolved.startsWith(PUBLIC_DIR)) {
    res.writeHead(403);
    res.end('Forbidden');
    return;
  }

  fs.readFile(resolved, (err, data) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Not Found');
      return;
    }
    const ext = path.extname(resolved).toLowerCase();
    res.writeHead(200, {
      'Content-Type': MIME_TYPES[ext] || 'application/octet-stream',
      'Cache-Control': ext === '.html' ? 'no-cache' : 'public, max-age=300',
    });
    res.end(data);
  });
}

const server = http.createServer(async (req, res) => {
  const urlObj = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  const pathname = urlObj.pathname;

  if (pathname === '/health') {
    return sendJson(res, 200, {
      status: 'ok',
      service: 'cde-portal',
      uptimeSec: Math.round(process.uptime()),
      lastProbeAt: latestHealth ? latestHealth.checkedAt : null,
    });
  }

  if (pathname === '/api/config') {
    return sendJson(res, 200, sanitizeConfigForClient(config));
  }

  if (pathname === '/api/health') {
    const force = urlObj.searchParams.get('refresh') === '1';
    try {
      // Return cached snapshot immediately unless caller explicitly requested a live refresh
      if (!force && latestHealth) {
        return sendJson(res, 200, latestHealth);
      }
      const data = await refreshHealth(true);
      return sendJson(res, 200, data);
    } catch (err) {
      return sendJson(res, 500, { error: err.message });
    }
  }

  serveStatic(pathname, res);
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`[cde-portal] Listening on http://0.0.0.0:${PORT}`);
  console.log(`[cde-portal] Monitoring ${config.services.length} CDE services and ${config.tunnels.length} Cloudflare tunnels (interval: ${pollInterval}ms)`);
});
