# CDE Production Hardening, Reliability & Scaling Recommendations

Actionable checklist of security, reliability, observability, and scaling improvements for the **Common Data Environment (CDE)** production deployment (`isems-cde`), ranked by priority.

---

## Priority Matrix Overview

| Tier | Focus Area | Primary Goal |
| :---: | :--- | :--- |
| **P1** | **Security & Access Hardening** | Vendor isolation, least-privilege keys, host port lockdown, secret hygiene |
| **P2** | **Stability, Disk & Log Volume Protection** | Prevent disk-full outages, CR2 SIEM heartbeat noise, and reboot regressions |
| **P3** | **Proactive Monitoring & Operations** | Automated alerting, Master Portal health matrix, one-command server healthcheck |
| **P4** | **Scaling & Future B2B Architecture** | Repeatable MoE vertical onboarding blueprint & RabbitMQ B2B queue evaluation |

---

## 1. Security & Access Hardening (`P1`)

- [ ] **Split Kong API keys per vendor & role (Least Privilege)**
  * *Current state:* Niagara Power, HikCentral Access, and Digital Twin consumers share `cde-building-power-key-2026` (`cde-building-power-client`).
  * *Improvement:* Provision separate Kong consumers & scoped route ACLs:
    * `niagara-power-vendor` -> `POST /v1/niagara/*` only
    * `hikcentral-vendor` -> `POST /v1/hikvision/events*` only
    * `moe-dt-readonly` -> `GET /v1/schools/*`, `GET /v1/hikvision/doors/status`, `GET /v1/sensors`, `GET /v1/kg/*` only
  * *Benefit:* Accurate per-vendor attribution in Kibana & CR2 (`consumer.username`), prevents read-only Digital Twins from posting fake telemetry, and allows revoking one vendor key without impacting others.

- [ ] **Lock down internal admin & datastore ports via host binding / UFW**
  * *Target ports:* `:8001` (Kong Admin), `:8002` (Kong Manager), `:9200` (Elasticsearch — currently `xpack.security.enabled=false`), `:5601` (Kibana), `:5433` (PostgreSQL Data Mart), `:6380` (Redis), `:9000/:9001` (MinIO).
  * *Improvement:* Bind admin ports to `127.0.0.1` in production Compose overrides or restrict to management LAN / VPN subnets via `ufw` (reference: `apigw/scripts/configure_ufw_kong.sh`).

- [ ] **Rotate default credentials before full production handover**
  * Rotate default passwords on PostgreSQL (`cdeadmin`), MinIO (`cdeadmin`), Grafana (`admin`), and CDE Master Portal (`admin` / `CdeAdmin!2026` in Logto `default` tenant).

- [ ] **Restrict CORS origins**
  * Replace wildcard `origins: ["*"]` in Kong (`apigw/scripts/setup_building_power.sh`) and FastAPI (`building/src/api.py`) with the finalized 3rd-party Digital Twin domain(s).

- [ ] **Secret hygiene in Git**
  * Keep live production credentials (`CR2_KAFKA_PASSWORD`, Cedalo UI password, Kong API keys) in server-only `.env` files or a secret manager rather than tracked Markdown/env files if repository access is ever widened beyond internal Ops.

---

## 2. Production Stability, Disk & Log Volume Protection (`P2`)

- [ ] **Filter routine 10-second Niagara no-change heartbeats out of CR2 SIEM**
  * *Why:* Once Niagara pushes every 10 seconds for 2 schools, that generates **~17,280 `POST` requests/day** (~34,560 combined Kong + `cde-cr2-direct` events/day) even when all points are steady.
  * *Improvement:* Keep full Kong request logs in local Elasticsearch (`cde-kong-logs-*`), while updating `building/src/api.py` and `elk/logstash/pipeline/cr2_siem_filter.rb` so routine `200 OK` Niagara heartbeats with `state_changes_detected == 0` are not forwarded to CR2 Kafka — shipping only **COV state changes, `alert_sent` faults, and `4xx`/`5xx` errors** to CR2.

- [ ] **Configure Elasticsearch Index Lifecycle Management (30-Day Retention)**
  * *Why:* Daily `cde-kong-logs-*`, `cde-cr2-audit-*`, and `cde-system-logs-*` indices grow indefinitely until Elasticsearch hits its read-only disk watermark (~95% disk).
  * *Improvement:* Attach a 30-day ILM delete policy (or weekly Curator/cron index cleanup) for all `cde-*` indices.

- [ ] **Enable Docker container log rotation across all Compose stacks**
  * Add `logging` limits to production Compose services so container JSON stdout logs cannot fill `/var/lib/docker`:
    ```yaml
    logging:
      driver: json-file
      options:
        max-size: "50m"
        max-file: "3"
    ```

- [ ] **Persist Linux kernel settings across server reboots**
  * Add `vm.max_map_count=262144` to `/etc/sysctl.conf` (and apply via `sudo sysctl -p`) so `cde-elasticsearch` starts cleanly after any host reboot.

- [ ] **Automate daily backups of stateful data**
  * Schedule a daily `cron` job backing up:
    1. PostgreSQL Data Mart (`docker exec cde-datamart-db pg_dump -U cdeadmin cde_datamart | gzip > ...`)
    2. Kong DB (`kong-db`)
    3. Mosquitto Dynamic Security ACLs (`MQ/mosquitto/data/dynamic-security.json`)
    4. Logto DB (`cde-logto-db`, once Portal is deployed)

- [ ] **Whitelist `!connectors/cr2-ca.pem` in root `.gitignore`**
  * `cr2-ca.pem` is a **public CA certificate** (not a private key). Tracking it in git prevents Docker Compose from auto-creating an empty directory at `connectors/cr2-ca.pem` on fresh Linux deployments.

---

## 3. Proactive Monitoring & Operations (`P3`)

- [ ] **Deploy `portal/` (Logto SSO Master Portal) & `grafana/` on the production server**
  * Brings the live Sub-Service Health Matrix (`cde-portal :8888`) and Smart Building / Security BI Dashboards (`cde-grafana :3000`) online alongside Kong, MQ, Building API, and ELK.

- [ ] **Configure automated operational alerts (Prometheus Alertmanager / Grafana Alerts)**
  * Send Telegram / Email / Webhook notifications when:
    * Any core container (`kong-gateway`, `cde-building-api`, `cde-mosquitto`, `cde-datamart-db`, `cde-elasticsearch`, `cde-logstash`, `cloudflared`) is down > 1 min
    * Host disk usage > 80% or RAM > 85%
    * Logstash `cr2-siem` persistent queue backlog grows or Kafka errors spike
    * Any school power feed stays `OFFLINE` (`is_stale: true`) > 5 minutes once live Niagara pushes begin

- [ ] **Add a single `scripts/healthcheck_all.sh` verification script on `/opt/cde`**
  * One command to verify all services after a deployment or reboot:
    * Kong (`:8001/status` + `tcp-log` plugin)
    * Building API (`:8095/health`)
    * Mosquitto TCP (`:1883`) & WebSocket (`:9002` HTTP 101)
    * PostgreSQL (`pg_isready`), Redis (`PING`), MinIO (`/minio/health/live`)
    * Elasticsearch (`_cluster/health`), Kibana (`:5601`), Logstash (`cr2-siem` `kafka` output active)
    * Public Cloudflare endpoints (`https://isems-office-cde.somesolutions.xyz`, `wss://isems-office-cde-mq.somesolutions.xyz:443`)

---

## 4. Scaling & Future B2B Architecture (`P4`)

- [ ] **Standardize the MoE vertical onboarding blueprint (Verticals #3–#10)**
  * Reuse the proven Power & HikCentral pattern for upcoming systems (CCTV/VA, Fire Alarm, HVAC, Lighting, Water/Energy):
    1. Brick v1.4 `.ttl` model + SHACL validation (`building/ontology/`)
    2. FastAPI webhook/poller adapter + COV / replay deduplication
    3. Bronze (MinIO) -> Silver (Postgres fact & latest status) -> Gold rollups
    4. Kong route with scoped vendor API key & rate limit
    5. Mosquitto retained `status` snapshot + granular PII-safe `events` over Cloudflare WSS (for Digital Twins)
    6. Dual ELK + CR2 SIEM audit logging

- [ ] **Evaluate `RabbitMQ` for Enterprise B2B Async Queues (when triggered)**
  * Keep **Kong HTTPS/Webhooks** (B2B ingress/egress), **Mosquitto WSS** (Digital Twin pub-sub), and **Redis Streams** (internal hot-path) as the active core today.
  * Introduce **RabbitMQ** (~250–400 MB RAM) only when B2B integrations require guaranteed delivery with automatic retries & Dead-Letter Queues (DLQs), competing process-once workers, or rule-based routing (e.g., Work Orders -> SAP / Maximo / ServiceNow / ERP).
  * Reserve self-hosted **Kafka / Redpanda** only if multi-site scale exceeds thousands of events/sec requiring 7–30 day multi-consumer replay.

---

## Related Documentation

* [CDE Master Architecture & Roadmap](../readme.md)
* [Monitoring Kong API Gateway, ELK & CR2 SIEM](monitor-api-gw-elk-cr2.md)
* [Production CDE & MQ URLs Quick Reference](3rd%20Party%20Integrations/urls.md)
* [Power & Access Testing & Reset Scripts](3rd%20Party%20Integrations/testing-and-reset-scripts.md)
