'use strict';

const http = require('http');
const https = require('https');
const net = require('net');
const tls = require('tls');
const dns = require('dns');

const dnsPromises = dns.promises;

/**
 * Fast, non-blocking IPv4 resolver:
 *  - Literal IPv4 -> immediate
 *  - Docker DNS & public domains -> c-ares dns.promises.resolve4() (bypasses UV_THREADPOOL starvation)
 *  - /etc/hosts entries (e.g. host.docker.internal, localhost) -> fallback dnsPromises.lookup()
 */
async function resolveIPv4(host) {
  if (net.isIPv4(host)) return host;
  if (host === 'localhost') return '127.0.0.1';
  if (host === 'host.docker.internal') {
    const res = await dnsPromises.lookup(host, { family: 4 });
    return res.address;
  }
  try {
    const addrs = await dnsPromises.resolve4(host);
    if (addrs && addrs.length > 0) return addrs[0];
  } catch (err) {
    // Only fall back to /etc/hosts if not a clear DNS miss
    if (err.code !== 'ENOTFOUND' && err.code !== 'ENODATA' && err.code !== 'ESERVFAIL') {
      try {
        const res = await dnsPromises.lookup(host, { family: 4 });
        return res.address;
      } catch {
        // fall through
      }
    }
    throw err;
  }
  const err = new Error(`No IPv4 address for ${host}`);
  err.code = 'ENOTFOUND';
  throw err;
}

function makeFixedLookup(ip) {
  return (_hostname, options, callback) => {
    if (typeof options === 'function') {
      return options(null, ip, 4);
    }
    if (options && options.all) {
      return callback(null, [{ address: ip, family: 4 }]);
    }
    return callback(null, ip, 4);
  };
}

async function probeTcp(host, port, timeoutMs) {
  const started = Date.now();
  let ip;
  try {
    ip = await resolveIPv4(host);
  } catch (err) {
    return {
      ok: false,
      latencyMs: Date.now() - started,
      detail: err.code || err.message,
      target: `${host}:${port}`,
    };
  }

  return new Promise((resolve) => {
    const socket = new net.Socket();
    let settled = false;

    const done = (ok, detail) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve({ ok, latencyMs: Date.now() - started, detail, target: `${host}:${port}` });
    };

    socket.setTimeout(timeoutMs);
    socket.once('connect', () => done(true, 'TCP connected'));
    socket.once('timeout', () => done(false, `TCP timeout (${timeoutMs}ms)`));
    socket.once('error', (err) => done(false, err.code || err.message));
    socket.connect(port, ip);
  });
}

async function probeHttp(urlStr, expectStatus, timeoutMs) {
  const started = Date.now();
  let parsed;
  try {
    parsed = new URL(urlStr);
  } catch {
    return { ok: false, latencyMs: 0, detail: 'Invalid URL', target: urlStr };
  }

  let ip;
  try {
    ip = await resolveIPv4(parsed.hostname);
  } catch (err) {
    return {
      ok: false,
      statusCode: null,
      latencyMs: Date.now() - started,
      detail: err.code || err.message,
      target: urlStr,
    };
  }

  return new Promise((resolve) => {
    const isHttps = parsed.protocol === 'https:';
    const lib = isHttps ? https : http;
    let settled = false;

    const done = (ok, statusCode, detail) => {
      if (settled) return;
      settled = true;
      resolve({
        ok,
        statusCode,
        latencyMs: Date.now() - started,
        detail,
        target: urlStr,
      });
    };

    const req = lib.request(
      {
        hostname: parsed.hostname,
        port: parsed.port || (isHttps ? 443 : 80),
        path: parsed.pathname + parsed.search,
        method: 'GET',
        timeout: timeoutMs,
        lookup: makeFixedLookup(ip),
        servername: isHttps ? parsed.hostname : undefined,
        rejectUnauthorized: false,
        headers: {
          'User-Agent': 'CDE-Portal-HealthProber/1.0',
          Host: parsed.host,
          Accept: '*/*',
        },
      },
      (res) => {
        res.resume();
        const ok = Array.isArray(expectStatus)
          ? expectStatus.includes(res.statusCode)
          : res.statusCode >= 200 && res.statusCode < 400;
        done(ok, res.statusCode, `HTTP ${res.statusCode}`);
      }
    );

    req.on('timeout', () => {
      req.destroy();
      done(false, null, `HTTP timeout (${timeoutMs}ms)`);
    });
    req.on('error', (err) => {
      done(false, null, err.code || err.message);
    });
    req.end();
  });
}

async function probeWsUpgrade(host, port, useTls, timeoutMs) {
  const started = Date.now();
  let ip;
  try {
    ip = await resolveIPv4(host);
  } catch (err) {
    return {
      ok: false,
      latencyMs: Date.now() - started,
      detail: err.code || err.message,
      target: `${useTls ? 'wss' : 'ws'}://${host}:${port}`,
    };
  }

  return new Promise((resolve) => {
    let settled = false;
    const socket = useTls
      ? tls.connect({
          host: ip,
          port,
          servername: host,
          rejectUnauthorized: false,
        })
      : net.connect({ host: ip, port });

    const done = (ok, detail) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve({
        ok,
        latencyMs: Date.now() - started,
        detail,
        target: `${useTls ? 'wss' : 'ws'}://${host}:${port}`,
      });
    };

    socket.setTimeout(timeoutMs);

    const sendUpgrade = () => {
      const req = [
        'GET / HTTP/1.1',
        `Host: ${host}:${port}`,
        'Upgrade: websocket',
        'Connection: Upgrade',
        'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==',
        'Sec-WebSocket-Version: 13',
        'Sec-WebSocket-Protocol: mqtt',
        '',
        '',
      ].join('\r\n');
      socket.write(req);
    };

    socket.once(useTls ? 'secureConnect' : 'connect', sendUpgrade);

    let buffer = '';
    socket.on('data', (chunk) => {
      buffer += chunk.toString('ascii');
      if (buffer.includes('\r\n')) {
        const firstLine = buffer.split('\r\n')[0] || '';
        if (firstLine.includes(' 101 ')) {
          done(true, 'WS 101 Switching Protocols');
        } else {
          done(false, firstLine || 'Unexpected WS response');
        }
      }
    });

    socket.once('timeout', () => done(false, `WS timeout (${timeoutMs}ms)`));
    socket.once('error', (err) => done(false, err.code || err.message));
  });
}

async function tryTargets(targets, fn) {
  let lastResult = { ok: false, latencyMs: 0, detail: 'No targets configured', target: '' };
  for (const t of targets) {
    const res = await fn(t);
    if (res.ok) return res;
    lastResult = res;
  }
  return lastResult;
}

async function probeService(service, timeoutMs) {
  const { probe } = service;
  if (!probe) {
    return { id: service.id, status: 'unknown', latencyMs: 0, detail: 'No probe configured' };
  }

  if (probe.type === 'http') {
    const res = await tryTargets(probe.targets, (url) => {
      const isFallback = url.includes('host.docker.internal');
      return probeHttp(url, probe.expectStatus, isFallback ? Math.min(timeoutMs, 1000) : timeoutMs);
    });
    return {
      id: service.id,
      status: res.ok ? 'up' : 'down',
      latencyMs: res.latencyMs,
      detail: res.detail,
      target: res.target,
    };
  }

  if (probe.type === 'tcp') {
    const res = await tryTargets(probe.targets, ({ host, port }) => {
      const isFallback = host === 'host.docker.internal';
      return probeTcp(host, port, isFallback ? Math.min(timeoutMs, 1000) : timeoutMs);
    });
    return {
      id: service.id,
      status: res.ok ? 'up' : 'down',
      latencyMs: res.latencyMs,
      detail: res.detail,
      target: res.target,
    };
  }

  if (probe.type === 'mqtt-ws') {
    const [tcpRes, wsRes] = await Promise.all([
      tryTargets(probe.tcpTargets, ({ host, port }) =>
        probeTcp(host, port, host === 'host.docker.internal' ? Math.min(timeoutMs, 1000) : timeoutMs)
      ),
      tryTargets(probe.wsTargets, ({ host, port }) =>
        probeWsUpgrade(host, port, false, host === 'host.docker.internal' ? Math.min(timeoutMs, 1000) : timeoutMs)
      ),
    ]);
    let status = 'down';
    if (tcpRes.ok && wsRes.ok) status = 'up';
    else if (tcpRes.ok || wsRes.ok) status = 'degraded';

    return {
      id: service.id,
      status,
      latencyMs: Math.max(tcpRes.latencyMs, wsRes.latencyMs),
      detail: `TCP: ${tcpRes.ok ? 'OK' : tcpRes.detail} | WS: ${wsRes.ok ? '101 OK' : wsRes.detail}`,
      target: `${tcpRes.target} & ${wsRes.target}`,
    };
  }

  if (probe.type === 'wss') {
    const res = await probeWsUpgrade(probe.host, probe.port, true, timeoutMs);
    return {
      id: service.id,
      status: res.ok ? 'up' : 'down',
      latencyMs: res.latencyMs,
      detail: res.detail,
      target: res.target,
    };
  }

  return { id: service.id, status: 'unknown', latencyMs: 0, detail: 'Unsupported probe type' };
}

async function runAllProbes(config) {
  const timeoutMs = config.app.probeTimeoutMs || 2500;
  const started = Date.now();

  const [serviceResults, tunnelResults] = await Promise.all([
    Promise.all(config.services.map((svc) => probeService(svc, timeoutMs))),
    config.app.probeCloudflare
      ? Promise.all(config.tunnels.map((t) => probeService(t, Math.max(timeoutMs, 3500))))
      : Promise.resolve([]),
  ]);

  const servicesMap = {};
  let up = 0;
  let degraded = 0;
  let down = 0;
  let totalLatency = 0;
  let latencyCount = 0;

  for (const r of serviceResults) {
    servicesMap[r.id] = r;
    if (r.status === 'up') {
      up++;
      totalLatency += r.latencyMs;
      latencyCount++;
    } else if (r.status === 'degraded') {
      degraded++;
    } else {
      down++;
    }
  }

  const tunnelsMap = {};
  let tunnelsUp = 0;
  for (const r of tunnelResults) {
    tunnelsMap[r.id] = r;
    if (r.status === 'up') tunnelsUp++;
  }

  return {
    checkedAt: new Date().toISOString(),
    durationMs: Date.now() - started,
    summary: {
      total: serviceResults.length,
      up,
      degraded,
      down,
      avgLatencyMs: latencyCount > 0 ? Math.round(totalLatency / latencyCount) : 0,
      tunnelsTotal: config.tunnels.length,
      tunnelsUp,
    },
    services: servicesMap,
    tunnels: tunnelsMap,
  };
}

module.exports = { runAllProbes };
