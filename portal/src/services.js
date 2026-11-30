'use strict';

/**
 * Declarative registry of all CDE / dat-shift AI sub-services,
 * environment URLs (local / LAN / Cloudflare Tunnel), and health probes.
 */

function env(key, fallback = '') {
  const val = process.env[key];
  return val !== undefined && val !== '' ? val : fallback;
}

function getPortalConfig() {
  const lanHost = env('CDE_LAN_HOST', '192.168.50.197');
  const imopsUrl = env('IMOPS_BASE_URL', `http://${lanHost}:13000`);
  const cfKong = env('CF_KONG_URL', 'https://isems-office-cde.somesolutions.xyz');
  const cfCedalo = env('CF_CEDALO_URL', 'https://isems-office-cde-celado.somesolutions.xyz');
  const cfMqttHost = env('CF_MQTT_HOST', 'isems-office-cde-mq.somesolutions.xyz');
  const cfPortal = env('CF_PORTAL_URL', '');

  const categories = [
    { id: 'gateway', label: 'API Gateway & WAF', icon: 'shield' },
    { id: 'orchestration', label: 'Workflow Orchestration', icon: 'workflow' },
    { id: 'mq', label: 'Message Queue (MQTT)', icon: 'radio' },
    { id: 'lakehouse', label: 'Data Lakehouse & Catalog', icon: 'database' },
    { id: 'edge', label: 'Edge Adapters & iMOPS', icon: 'cpu' },
    { id: 'observability', label: 'Observability & Logs', icon: 'activity' },
  ];

  const services = [
    // -------------------------------------------------------------------------
    // 1. API Gateway & Security
    // -------------------------------------------------------------------------
    {
      id: 'kong-manager',
      name: 'Kong Manager UI',
      category: 'gateway',
      description: 'Manage Kong OSS 3.9 services, routes, consumers, API keys, and rate-limit plugins.',
      container: 'kong-gateway',
      ports: ['8002 (UI)', '8001 (Admin)'],
      protocol: 'HTTP',
      embeddable: true,
      urls: {
        local: 'http://localhost:8002',
        lan: `http://${lanHost}:8002`,
        cloudflare: null,
      },
      credentialsHint: 'Local / LAN admin UI (no login locally)',
      probe: {
        type: 'http',
        targets: [
          'http://kong-gateway:8001/status',
          'http://host.docker.internal:8001/status',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'kong-proxy',
      name: 'Kong API Proxy & WAF',
      category: 'gateway',
      description: 'Perimeter HTTPS/HTTP ingress with key-auth, basic-auth, ACLs, and Redis 30 req/10s WAF lockout.',
      container: 'kong-gateway',
      ports: ['8088 (HTTP)', '8443 (HTTPS)'],
      protocol: 'HTTPS / REST',
      embeddable: false,
      urls: {
        local: 'http://localhost:8088',
        lan: `http://${lanHost}:8088`,
        cloudflare: cfKong,
      },
      credentialsHint: 'Protected per-route via X-API-Key or Basic Auth',
      probe: {
        type: 'http',
        targets: [
          'http://kong-gateway:8000',
          'http://host.docker.internal:8088',
        ],
        expectStatus: [200, 401, 403, 404],
      },
    },
    {
      id: 'kong-redis',
      name: 'Kong WAF Redis Jail',
      category: 'gateway',
      description: 'In-memory sliding burst window (waf:rate:<ip>) and 60s IP penalty lockout store (fail-open).',
      container: 'kong-redis',
      ports: ['6380 (Host)', '6379 (Internal)'],
      protocol: 'Redis RESP',
      embeddable: false,
      urls: {
        local: null,
        lan: null,
        cloudflare: null,
      },
      endpointDisplay: 'kong-redis:6379 (host :6380)',
      credentialsHint: 'Internal cde-network service',
      probe: {
        type: 'tcp',
        targets: [
          { host: 'kong-redis', port: 6379 },
          { host: 'host.docker.internal', port: 6380 },
        ],
      },
    },

    // -------------------------------------------------------------------------
    // 2. Workflow Orchestration
    // -------------------------------------------------------------------------
    {
      id: 'n8n-studio',
      name: 'n8n Automation Studio',
      category: 'orchestration',
      description: 'Proscalar webhook classifier, office-hours door suppression, TPI polling, and MQTT/iMOPS flows.',
      container: 'n8n-server / n8n-proxy',
      ports: ['5678 (HTTPS)'],
      protocol: 'HTTPS',
      embeddable: true,
      embedNote: 'iFrame-ready (SameSite=None; Secure). Accept local self-signed cert once if embedding locally.',
      urls: {
        local: 'https://localhost:5678',
        lan: `https://${lanHost}:5678`,
        cloudflare: null,
      },
      credentialsHint: 'n8n local admin account',
      probe: {
        type: 'http',
        targets: [
          'http://n8n-server:5678/healthz',
          'https://host.docker.internal:5678/healthz',
        ],
        expectStatus: [200],
      },
    },

    // -------------------------------------------------------------------------
    // 3. Message Queue (MQTT)
    // -------------------------------------------------------------------------
    {
      id: 'cedalo-ui',
      name: 'Cedalo MQTT Management UI',
      category: 'mq',
      description: 'Manage per-topic Mosquitto Dynamic Security roles, client credentials, ACLs, and live Topic Tree.',
      container: 'cde-mq-ui',
      ports: ['8089 (Host)', '8088 (Internal)'],
      protocol: 'HTTP / HTTPS',
      embeddable: true,
      urls: {
        local: 'http://localhost:8089',
        lan: `http://${lanHost}:8089`,
        cloudflare: cfCedalo,
      },
      credentialsHint: 'admin (see MQ/.env MMC_ADMIN_PASSWORD)',
      probe: {
        type: 'http',
        targets: [
          'http://cde-mq-ui:8088/',
          'http://host.docker.internal:8089/',
        ],
        expectStatus: [200, 302, 303],
      },
    },
    {
      id: 'mosquitto-broker',
      name: 'Mosquitto MQTT Broker (TCP + WSS)',
      category: 'mq',
      description: 'Eclipse Mosquitto 2 broker with deny-by-default Dynamic Security. TCP :1883 internal, WS :9002 for Cloudflare WSS.',
      container: 'cde-mosquitto',
      ports: ['1883 (TCP)', '9002 (WS)'],
      protocol: 'MQTT / WSS',
      embeddable: false,
      urls: {
        local: 'ws://localhost:9002',
        lan: `ws://${lanHost}:9002`,
        cloudflare: `wss://${cfMqttHost}:443`,
      },
      copyOnly: true,
      endpointDisplay: `wss://${cfMqttHost}:443`,
      credentialsHint: 'Publisher: cde-publisher | Subscribers: per-topic clients in Cedalo UI',
      probe: {
        type: 'mqtt-ws',
        tcpTargets: [
          { host: 'cde-mosquitto', port: 1883 },
          { host: 'host.docker.internal', port: 1883 },
        ],
        wsTargets: [
          { host: 'cde-mosquitto', port: 9001 },
          { host: 'host.docker.internal', port: 9002 },
        ],
      },
    },

    // -------------------------------------------------------------------------
    // 4. Data Lakehouse & Catalog
    // -------------------------------------------------------------------------
    {
      id: 'gold-explorer',
      name: 'Gold Data Mart Web Explorer',
      category: 'lakehouse',
      description: 'Browse published Gold security KPIs, hotspots, SLA compliance, device reliability, and BACnet sensors.',
      container: 'cde-datamart-etl',
      ports: ['8090 (HTTP)'],
      protocol: 'HTTP / REST',
      embeddable: true,
      urls: {
        local: 'http://localhost:8090/',
        lan: `http://${lanHost}:8090/`,
        cloudflare: `${cfKong}/api/v1/datamart/security/kpis`,
      },
      credentialsHint: 'Kong Key: cde_live_demo_2026_key (when via Kong)',
      probe: {
        type: 'http',
        targets: [
          'http://cde-datamart-etl:8090/health',
          'http://cde-datamart-etl:8090/',
          'http://host.docker.internal:8090/health',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'data-catalog',
      name: 'Data Catalogue & API Key Portal',
      category: 'lakehouse',
      description: 'Self-service dataset catalog, Bronze/Silver/Gold schema reference, CSV exports, and consumer API keys.',
      container: 'cde-datamart-etl',
      ports: ['8090 (/catalog)'],
      protocol: 'HTTP',
      embeddable: true,
      urls: {
        local: 'http://localhost:8090/catalog',
        lan: `http://${lanHost}:8090/catalog`,
        cloudflare: null,
      },
      credentialsHint: 'Local / LAN portal',
      probe: {
        type: 'http',
        targets: [
          'http://cde-datamart-etl:8090/catalog',
          'http://host.docker.internal:8090/catalog',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'minio-console',
      name: 'MinIO Object Storage Console',
      category: 'lakehouse',
      description: 'S3 Medallion Lakehouse buckets: lake-raw (Bronze), lake-curated (Silver), and lake-publish (Gold).',
      container: 'cde-minio',
      ports: ['9001 (Console)', '9000 (S3 API)'],
      protocol: 'S3 / HTTP',
      embeddable: false,
      urls: {
        local: 'http://localhost:9001',
        lan: `http://${lanHost}:9001`,
        cloudflare: null,
      },
      credentialsHint: 'cdeadmin (see datamart/.env)',
      probe: {
        type: 'http',
        targets: [
          'http://cde-minio:9000/minio/health/live',
          'http://host.docker.internal:9000/minio/health/live',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'datamart-postgres',
      name: 'PostgreSQL Data Mart DB',
      category: 'lakehouse',
      description: 'PostgreSQL 16 analytical & star-schema store (raw.*, silver.*, mart_security.*) with <5ms queries.',
      container: 'cde-datamart-db',
      ports: ['5433 (Host)', '5432 (Internal)'],
      protocol: 'PostgreSQL',
      embeddable: false,
      urls: {
        local: null,
        lan: null,
        cloudflare: null,
      },
      endpointDisplay: `postgresql://cdeadmin@localhost:5433/cde_datamart`,
      credentialsHint: 'cdeadmin / cde_datamart',
      probe: {
        type: 'tcp',
        targets: [
          { host: 'cde-datamart-db', port: 5432 },
          { host: 'host.docker.internal', port: 5433 },
        ],
      },
    },

    // -------------------------------------------------------------------------
    // 5. Edge Adapters & iMOPS
    // -------------------------------------------------------------------------
    {
      id: 'bacnet-adapter',
      name: 'MITEC BACnet Edge Adapter',
      category: 'edge',
      description: 'Live status for zaarr-bacnet-gw-01 (Optergy P864, 12 environmental & safety dry-contact sensors).',
      container: 'cde-datamart-etl',
      ports: ['8090 (/api/v1/bacnet/status)'],
      protocol: 'HTTP / JSON',
      embeddable: true,
      urls: {
        local: 'http://localhost:8090/api/v1/bacnet/status',
        lan: `http://${lanHost}:8090/api/v1/bacnet/status`,
        cloudflare: `${cfKong}/api/v1/bacnet/status`,
      },
      credentialsHint: 'Via Kong requires X-API-Key: zaarr-bacnet-gw01-key-2026',
      probe: {
        type: 'http',
        targets: [
          'http://cde-datamart-etl:8090/api/v1/bacnet/status',
          'http://host.docker.internal:8090/api/v1/bacnet/status',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'imops-platform',
      name: 'iMOPS Operational Platform',
      category: 'edge',
      description: 'Downstream incident command center, SOP automation, BACnet sensor updates, and Vizzio 3D Digital Twin.',
      container: 'External Host (:13000)',
      ports: ['13000 (API)'],
      protocol: 'HTTP / WS',
      embeddable: false,
      urls: {
        local: 'http://localhost:13000',
        lan: imopsUrl,
        cloudflare: null,
      },
      credentialsHint: `Configured target: ${imopsUrl}`,
      probe: {
        type: 'http',
        targets: [
          `${imopsUrl.replace(/\/$/, '')}/health`,
          imopsUrl,
        ],
        expectStatus: [200, 301, 302, 401, 403, 404],
      },
    },

    // -------------------------------------------------------------------------
    // 6. Observability & Logs
    // -------------------------------------------------------------------------
    {
      id: 'grafana-bi',
      name: 'Grafana BI & Infra Dashboards',
      category: 'observability',
      description: 'Unified Security Data Mart BI dashboards, host CPU/RAM/disk telemetry, and Kong latency P95/P99.',
      container: 'cde-grafana',
      ports: ['3000 (HTTP)'],
      protocol: 'HTTP',
      embeddable: true,
      embedNote: 'Set GF_SECURITY_ALLOW_EMBEDDING=true in grafana/.env to embed inside Workspace.',
      urls: {
        local: 'http://localhost:3000/d/cde-security-datamart',
        lan: `http://${lanHost}:3000/d/cde-security-datamart`,
        cloudflare: null,
      },
      credentialsHint: 'admin (see grafana/.env)',
      probe: {
        type: 'http',
        targets: [
          'http://cde-grafana:3000/api/health',
          'http://host.docker.internal:3000/api/health',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'prometheus-tsdb',
      name: 'Prometheus TSDB',
      category: 'observability',
      description: '15-second scrape engine collecting Node Exporter (:9100), cAdvisor (:8085), and Kong Prometheus metrics.',
      container: 'cde-prometheus',
      ports: ['9090 (HTTP)'],
      protocol: 'HTTP',
      embeddable: true,
      urls: {
        local: 'http://localhost:9090/targets',
        lan: `http://${lanHost}:9090/targets`,
        cloudflare: null,
      },
      credentialsHint: 'No login required locally',
      probe: {
        type: 'http',
        targets: [
          'http://cde-prometheus:9090/-/healthy',
          'http://host.docker.internal:9090/-/healthy',
        ],
        expectStatus: [200],
      },
    },
    {
      id: 'kibana-logs',
      name: 'Kibana Log Analytics (ELK)',
      category: 'observability',
      description: 'Centralized search & log analytics across Kong access logs, n8n workflows, iMOPS, and containers.',
      container: 'cde-kibana',
      ports: ['5601 (HTTP)'],
      protocol: 'HTTP',
      embeddable: true,
      urls: {
        local: 'http://localhost:5601',
        lan: `http://${lanHost}:5601`,
        cloudflare: null,
      },
      credentialsHint: 'Local ELK Stack',
      probe: {
        type: 'http',
        targets: [
          'http://cde-kibana:5601/api/status',
          'http://host.docker.internal:5601/api/status',
        ],
        expectStatus: [200, 302],
      },
    },
    {
      id: 'elasticsearch',
      name: 'Elasticsearch Engine',
      category: 'observability',
      description: 'Full-text log index & analytics storage backing Kibana and Logstash pipelines.',
      container: 'cde-elasticsearch',
      ports: ['9200 (HTTP)'],
      protocol: 'HTTP / JSON',
      embeddable: false,
      urls: {
        local: 'http://localhost:9200/_cluster/health?pretty',
        lan: `http://${lanHost}:9200/_cluster/health?pretty`,
        cloudflare: null,
      },
      credentialsHint: 'Internal ELK cluster API',
      probe: {
        type: 'http',
        targets: [
          'http://cde-elasticsearch:9200/_cluster/health',
          'http://host.docker.internal:9200/_cluster/health',
        ],
        expectStatus: [200],
      },
    },
  ];

  const tunnels = [
    {
      id: 'cf-kong',
      name: 'Cloudflare Edge — Kong API Gateway',
      url: cfKong,
      target: 'localhost:8088 (Kong Proxy)',
      probe: {
        type: 'http',
        targets: [cfKong],
        expectStatus: [200, 401, 403, 404],
      },
    },
    {
      id: 'cf-mq',
      name: 'Cloudflare Edge — Mosquitto WSS',
      url: `wss://${cfMqttHost}:443`,
      target: 'localhost:9002 (Mosquitto WS)',
      probe: {
        type: 'wss',
        host: cfMqttHost,
        port: 443,
      },
    },
    {
      id: 'cf-cedalo',
      name: 'Cloudflare Edge — Cedalo MQTT UI',
      url: cfCedalo,
      target: 'localhost:8089 (Cedalo Admin UI)',
      probe: {
        type: 'http',
        targets: [cfCedalo],
        expectStatus: [200, 302, 303, 401, 403],
      },
    },
  ];

  return {
    app: {
      name: 'CDE / dat-shift AI Command Portal',
      version: '1.0.0',
      pollIntervalMs: Number(env('HEALTH_POLL_INTERVAL_MS', '15000')),
      probeTimeoutMs: Number(env('HEALTH_PROBE_TIMEOUT_MS', '2500')),
      probeCloudflare: env('PROBE_CLOUDFLARE', 'true').toLowerCase() === 'true',
      lanHost,
      cfPortal,
      auth: {
        provider: env('LOGTO_ENDPOINT', '') ? 'logto' : 'local',
        ssoEnabled: Boolean(env('LOGTO_ENDPOINT', '')),
        role: 'ADMIN',
      },
    },
    categories,
    services,
    tunnels,
  };
}

module.exports = { getPortalConfig };
