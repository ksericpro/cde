/**
 * Real-time Docker Socket Log Streamer for ELK + CR2 SIEM
 *
 * Streams stdout/stderr from Docker Engine API (/var/run/docker.sock) in real time:
 *   1. Indexes all matching container logs into local Elasticsearch (:9200)
 *      (works automatically on Windows Docker Desktop "local" binary log driver).
 *   2. Forwards security, auth, admin, error, and alert lines from imops-*, n8n-*,
 *      kong-*, and cde-* containers to Logstash TCP :5001 so the isolated `cr2-siem`
 *      pipeline redacts secrets, enforces the 9-field CR2 schema, and ships to
 *      CR2 Kafka (cr2.in.cde-kafka) on both Windows and Linux.
 */
const http = require('http');
const net = require('net');
const crypto = require('crypto');

const ES_HOST = process.env.ES_HOST || 'elasticsearch';
const ES_PORT = parseInt(process.env.ES_PORT || '9200', 10);
const LOGSTASH_HOST = process.env.LOGSTASH_HOST || 'logstash';
const LOGSTASH_CR2_PORT = parseInt(process.env.LOGSTASH_CR2_PORT || '5001', 10);
const SOCKET_PATH = '/var/run/docker.sock';

const TARGET_PREFIXES = ['imops-', 'n8n-', 'kong-', 'cde-'];
const EXCLUDED_CONTAINERS = new Set([
  'cde-elasticsearch',
  'cde-logstash',
  'cde-kibana',
  'cde-filebeat',
  'cde-docker-log-streamer',
  'cde-cadvisor',
  'cde-prometheus',
  'cde-node-exporter',
  'imops-node-exporter',
]);

const activeStreams = new Set();

// Persistent non-blocking TCP client to Logstash :5001 (auto-reconnects if Logstash restarts)
let lsSocket = null;
let lsConnected = false;
let lsConnecting = false;

function ensureLogstashConnection() {
  if (lsConnected || lsConnecting) return;
  lsConnecting = true;
  const sock = new net.Socket();
  sock.setKeepAlive(true, 15000);
  sock.connect(LOGSTASH_CR2_PORT, LOGSTASH_HOST, () => {
    lsSocket = sock;
    lsConnected = true;
    lsConnecting = false;
    console.log(`[+] Connected to Logstash CR2 ingress (${LOGSTASH_HOST}:${LOGSTASH_CR2_PORT})`);
  });
  sock.on('error', () => {
    lsConnected = false;
    lsConnecting = false;
    lsSocket = null;
  });
  sock.on('close', () => {
    lsConnected = false;
    lsConnecting = false;
    lsSocket = null;
  });
}

function mapComponent(containerName) {
  if (/portal|logto/i.test(containerName)) return 'cde-portal';
  if (/building/i.test(containerName)) return 'building-api';
  if (/datamart/i.test(containerName)) return 'datamart-etl';
  if (/n8n/i.test(containerName)) return 'n8n-workflow';
  if (/mosquitto|mq/i.test(containerName)) return 'mq-broker';
  if (/kong/i.test(containerName)) return 'api-gateway';
  if (/imops/i.test(containerName)) return 'imops-application';
  return containerName;
}

function buildCr2AuditEvent(containerName, ts, msg) {
  const lower = msg.toLowerCase();

  // Classify security/audit/error/alert events; skip routine info/health chatter
  let logType = null;
  let action = null;

  if (/\b(login|logout|sign_in|signin|oidc|authenticated|unauthorized|not_authorized|invalid_credentials)\b/.test(lower)) {
    logType = 'login';
    action = 'authenticate';
  } else if (/\b(rbac|acl|role|permission|admin_change|policy|provisioning|route.*created|route.*updated)\b/.test(lower)) {
    logType = 'admin_change';
    action = 'admin_operation';
  } else if (/\b(power_loss|fire_alarm|alarm|alert|tamper|intrusion|smoking|crowding|correlation|incident created)\b/.test(lower)) {
    logType = 'alert_sent';
    action = 'dispatch_alert';
  } else if (/\b(error|exception|fatal|failed|quarantined|denied|forbidden|401|403|429|500|502|503|timed out)\b/.test(lower)) {
    logType = 'error';
    action = 'service_error';
  }

  if (!logType) return null;

  const isFailure = /\b(error|exception|fatal|fail|failed|denied|unauthorized|not_authorized|forbidden|quarantined|invalid|401|403|429|500|502|503|timed out)\b/.test(lower);
  const component = mapComponent(containerName);
  const payload = {
    time: ts,
    component,
    log_type: logType,
    user: `svc.${component}`,
    source_ip: '127.0.0.1',
    action,
    target: containerName,
    result: isFailure ? 'failure' : 'success',
    message: msg.slice(0, 1024),
  };
  if (isFailure) {
    payload.reason = 'container_log_failure';
  }
  return payload;
}

function forwardToLogstashCr2(containerName, ts, msg) {
  const cr2Event = buildCr2AuditEvent(containerName, ts, msg);
  if (!cr2Event) return;
  if (!lsConnected || !lsSocket || lsSocket.destroyed) {
    ensureLogstashConnection();
    return;
  }
  try {
    lsSocket.write(JSON.stringify(cr2Event) + '\n');
  } catch (_err) {
    lsConnected = false;
  }
}

function indexLogLine(containerName, rawLine) {
  if (!rawLine || !rawLine.trim()) return;
  if (rawLine.includes('[DEBUG] GET /api/health') || rawLine.includes('GET /health')) return;

  let ts = new Date().toISOString();
  let msg = rawLine.trim();

  const isoMatch = msg.match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s+(.*)$/);
  if (isoMatch) {
    ts = isoMatch[1];
    msg = isoMatch[2];
  }

  let logSource = 'cde-system';
  let indexPrefix = 'cde-system-logs';
  if (containerName.startsWith('imops-')) {
    logSource = 'imops-application';
    indexPrefix = 'cde-imops-logs';
  } else if (containerName.startsWith('n8n-')) {
    logSource = 'n8n-workflow-engine';
    indexPrefix = 'cde-n8n-logs';
  } else if (containerName.startsWith('kong-')) {
    logSource = 'kong-service';
    indexPrefix = 'cde-kong-logs';
  }

  const datePart = ts.slice(0, 10).replace(/-/g, '.');
  const indexName = `${indexPrefix}-${datePart}`;
  const isError = /\b(error|exception|fail|failed|fatal|400|401|403|404|500|502|503)\b/i.test(msg);
  const docId = crypto.createHash('sha1').update(`${containerName}:${ts}:${msg}`).digest('hex');

  const body = JSON.stringify({
    '@timestamp': ts,
    log_source: logSource,
    container: { name: containerName },
    service: { name: containerName },
    response: { status: isError ? 500 : 200 },
    message: msg,
  });

  // 1. Index into local Elasticsearch (:9200)
  const req = http.request({
    hostname: ES_HOST,
    port: ES_PORT,
    path: `/${indexName}/_doc/${docId}`,
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(body),
    },
  }, (res) => {
    res.resume();
  });
  req.on('error', () => {});
  req.write(body);
  req.end();

  // 2. Forward security/auth/admin/error/alert events to Logstash :5001 -> CR2 SIEM
  forwardToLogstashCr2(containerName, ts, msg);
}

function attachContainerStream(containerId, containerName) {
  if (activeStreams.has(containerId)) return;
  activeStreams.add(containerId);
  const sinceSec = Math.floor(Date.now() / 1000) - 60;

  const req = http.request({
    socketPath: SOCKET_PATH,
    path: `/containers/${containerId}/logs?follow=1&stdout=1&stderr=1&timestamps=1&since=${sinceSec}`,
    method: 'GET',
  }, (res) => {
    console.log(`[+] Streaming live logs from container: ${containerName}`);
    let remainder = '';
    res.on('data', (chunk) => {
      const text = remainder + chunk.toString('utf8').replace(/[\x00-\x08\x0B\x0C\x0E-\x1F]/g, '');
      const lines = text.split(/\r?\n/);
      remainder = lines.pop() || '';
      for (const line of lines) {
        const cleaned = line.replace(/^.*?(?=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})/, '');
        indexLogLine(containerName, cleaned);
      }
    });
    res.on('end', () => {
      activeStreams.delete(containerId);
    });
    res.on('error', () => {
      activeStreams.delete(containerId);
    });
  });

  req.on('error', () => {
    activeStreams.delete(containerId);
  });
  req.end();
}

function discoverContainers() {
  ensureLogstashConnection();
  const req = http.request({
    socketPath: SOCKET_PATH,
    path: '/containers/json',
    method: 'GET',
  }, (res) => {
    let data = '';
    res.on('data', (c) => (data += c));
    res.on('end', () => {
      try {
        const list = JSON.parse(data);
        for (const c of list) {
          const name = ((c.Names && c.Names[0]) || '').replace(/^\//, '');
          if (EXCLUDED_CONTAINERS.has(name)) continue;
          if (TARGET_PREFIXES.some((p) => name.startsWith(p))) {
            attachContainerStream(c.Id, name);
          }
        }
      } catch (_e) {}
    });
  });
  req.on('error', () => {});
  req.end();
}

console.log('[*] Starting real-time Docker Socket Log Streamer for ELK + CR2 SIEM...');
discoverContainers();
setInterval(discoverContainers, 10000);
