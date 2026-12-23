# Common Data Environment (CDE) / `dat-shift AI` — Master Architecture & Operations Guide

The **Common Data Environment (CDE)** (evolving into **`dat-shift AI`**) is an enterprise on-premise & hybrid-cloud integration, orchestration, messaging, and **Medallion Data Lakehouse** platform for critical buildings, security operations, and 3D Digital Twin command centers.

---

## 1. End-to-End Master Architecture

![Common Data Environment (CDE) — Unified Multi-Vertical, Brick Ontology & Medallion Lakehouse Architecture](presentation/2.%20CDE%20Unified%20Multi-Vertical%20Brick%20Ontology%20Architecture.png)

---

## 2. Repository Directory Structure & Runbooks

| Folder / File | Component | Primary Documentation / Runbook |
| :--- | :--- | :--- |
| **[`apigw/`](file:///c:/Projects/cde/apigw)** | **Kong API Gateway OSS 3.9** + Redis WAF Penalty Lockout + Provisioning Scripts | • [apigw/readme.md](file:///c:/Projects/cde/apigw/readme.md)<br>• [SICC VA & Twin Guide](file:///c:/Projects/cde/apigw/docs/VA_SICC_Kong_Gateway_Implementation.md)<br>• [DORS VA Guide](file:///c:/Projects/cde/apigw/docs/VA_DORS_Kong_Gateway_Implementation.md)<br>• [WAF & Proscalar Guide](file:///c:/Projects/cde/apigw/docs/implement_waf_features.md) |
| **[`n8n/`](file:///c:/Projects/cde/n8n)** | **n8n Workflow Orchestration Engine** (`n8n-server` + SSL `n8n-proxy`) | • [n8n/README.md](file:///c:/Projects/cde/n8n/README.md)<br>• [Workflow Import & Lifecycle Guide](file:///c:/Projects/cde/n8n/docs/workflow_import_and_management_guide.md) |
| **[`datamart/`](file:///c:/Projects/cde/datamart)** | **Medallion Data Lakehouse** (MinIO + PostgreSQL 16 + Node.js ETL, Gold Explorer & BACnet Adapter) | • [docs/bacnet-integrate-setup.md](file:///c:/Projects/cde/docs/bacnet-integrate-setup.md)<br>• [datamart/etl/imops_datamart_etl.js](file:///c:/Projects/cde/datamart/etl/imops_datamart_etl.js)<br>• [datamart/sql/01_init_schemas_and_tables.sql](file:///c:/Projects/cde/datamart/sql/01_init_schemas_and_tables.sql) |
| **[`building/`](file:///c:/Projects/cde/building)** | **Smart Building Vertical** (Brick Ontology v1.4, PostgreSQL KG, MoE Niagara Power & Fire `D15`, HikCentral Pro Access + A.3, Navori QL Digital Signage `D16`, Optergy BACnet, Proscalar & SICC VA) | • [building/README.md](file:///c:/Projects/cde/building/README.md)<br>• [building/VERIFICATION_GUIDE.md](file:///c:/Projects/cde/building/VERIFICATION_GUIDE.md)<br>• [Building Architecture](file:///c:/Projects/cde/docs/Data%20Ontology/Building_Vertical_Data_and_API_Architecture.md) |
| **[`MQ/`](file:///c:/Projects/cde/MQ)** | **CDE Message Queue** (Eclipse Mosquitto 2 + Cedalo Management Center 2.6.4) | • [MQ/readme.md](file:///c:/Projects/cde/MQ/readme.md)<br>• [MQ/production_mq_manual.md](file:///c:/Projects/cde/MQ/production_mq_manual.md)<br>• [MQ/docs/quickstart.md](file:///c:/Projects/cde/MQ/docs/quickstart.md) |
| **[`portal/`](file:///c:/Projects/cde/portal)** | **Unified CDE / `dat-shift AI` Master Portal** (Service Launchpad, Workspace & Live Health Matrix) | • [portal/readme.md](file:///c:/Projects/cde/portal/readme.md)<br>• [portal/scripts/deploy_portal.sh](file:///c:/Projects/cde/portal/scripts/deploy_portal.sh)<br>• [portal/scripts/deploy_portal.ps1](file:///c:/Projects/cde/portal/scripts/deploy_portal.ps1) |
| **[`grafana/`](file:///c:/Projects/cde/grafana)** | **Grafana + Prometheus + cAdvisor + Node Exporter** Monitoring & Gold BI Dashboards | • [grafana/readme.md](file:///c:/Projects/cde/grafana/readme.md)<br>• [Grafana & Prometheus Setup Guide](file:///c:/Projects/cde/grafana/docs/Grafana_Prometheus_Monitoring_Setup.md) |
| **[`elk/`](file:///c:/Projects/cde/elk)** | **Elasticsearch + Logstash (Multi-Pipeline) + Kibana + Filebeat** Centralized Logging & CR2 SIEM Normalizer | • [elk/readme.md](file:///c:/Projects/cde/elk/readme.md)<br>• [Kong, ELK, MQ & CR2 Monitoring & Debugging Runbook](file:///c:/Projects/cde/docs/monitor-api-gw-elk-cr2.md)<br>• [CR2 Integration Plan](file:///c:/Projects/cde/connectors/CR2_SIEM_INTEGRATION_PLAN.md) |
| **[`connectors/`](file:///c:/Projects/cde/connectors)** | **CR2 SIEM Kafka Connector** (`SASL_SSL` / `SCRAM-SHA-512`, Pydantic Validator, Secret Guard & 25 Masked Samples) | • [connectors/readme.md](file:///c:/Projects/cde/connectors/readme.md)<br>• [CR2 Integration Plan](file:///c:/Projects/cde/connectors/CR2_SIEM_INTEGRATION_PLAN.md) |
| **[`docs/3rd Party Integrations/`](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations)** | **MoE 3rd-Party Integrations** (Niagara Power, HikCentral Pro Access, Navori Digital Signage, DT Simulator & Prod Credentials) | • [Production URLs & Credentials](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/urls.md)<br>• [Digital Twin Quick Guide (Cloudflare)](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide.md) · [LAN `192.168.1.9`](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide-192.168.1.9.md) · [Power & Access DT HTML](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/power_digital_twin_simulator.html) · [Signage Live Map DT HTML](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/signage_digital_twin_simulator.html)<br>• [End-to-End UAT Test Playbook (12 Tests)](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/cde-uat-test-playbook.md) · [Testing & Reset Scripts](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/testing-and-reset-scripts.md)<br>• [Niagara Vendor Quick Guide](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/niagara-vendor-quick-guide.md) · [Hikvision Vendor Quick Guide](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-vendor-quick-guide.md) · [Hikvision A.3 Subscription Guide](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-event-subscription-guide.md)<br>• [Niagara Implementation](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/niagara-implementation.md) · [Hikvision Access](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-implementation.md) · [Navori Digital Signage](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/navori-implementation-guide.md) |
| **[`docs/`](file:///c:/Projects/cde/docs)** | **Architecture Specifications, Hardening Checklist & `dat-shift AI` Roadmap** | • [Fresh Server Deployment — Windows](file:///c:/Projects/cde/docs/fresh-server-deployment-windows.md) · [Linux](file:///c:/Projects/cde/docs/fresh-server-deployment-linux.md)<br>• [Production Hardening & Improvements Checklist](file:///c:/Projects/cde/docs/cde-production-recommendations.md)<br>• [Kong, ELK, MQ & CR2 Monitoring & Debugging Runbook](file:///c:/Projects/cde/docs/monitor-api-gw-elk-cr2.md)<br>• [docs/bacnet-integrate-setup.md](file:///c:/Projects/cde/docs/bacnet-integrate-setup.md)<br>• [docs/predictive + cognitive.md](file:///c:/Projects/cde/docs/predictive%20+%20cognitive.md)<br>• [docs/development_plan.md](file:///c:/Projects/cde/docs/development_plan.md) |

---

## 3. Master Port Allocations, Public URLs & Credentials

| Service | Container Name | Host Port | Local URL | Public Cloudflare Tunnel URL | Default / Production Credentials |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **CDE Master Portal & Launchpad** | `cde-portal` | `8888` | [http://localhost:8888](http://localhost:8888) | *(Optional Cloudflare Tunnel)* | Logto OIDC SSO (`admin` / `CdeAdmin!2026` in `default` tenant) |
| **Logto Identity & SSO (OIDC)** | `cde-logto` / `cde-logto-db` | `3001` *(OIDC)*<br>`3002` *(Console)* | • [http://localhost:3002](http://localhost:3002) *(Admin)*<br>• `http://localhost:3001/oidc` | *(Optional Cloudflare Tunnel)* | Admin Console login (`admin` tenant at `:3002`) |
| **Kong API Proxy (HTTP/HTTPS)** | `kong-gateway` | `8088` / `8443` | `http://localhost:8088` | **[https://isems-office-cde.somesolutions.xyz](https://isems-office-cde.somesolutions.xyz)** | Protected per-route via `X-API-Key` or Basic Auth |
| **Kong Manager UI** | `kong-gateway` | `8002` | [http://localhost:8002](http://localhost:8002) | *(Internal / LAN only)* | No login required locally |
| **Kong Admin REST API** | `kong-gateway` | `8001` | [http://localhost:8001](http://localhost:8001) | *(Internal / LAN only)* | Internal Admin API |
| **Kong WAF Redis Store** | `kong-redis` | `6380` | `localhost:6380` | *(Internal `cde-network`)* | Internal (`kong-redis:6379`) |
| **n8n Workflow Engine** | `n8n-proxy` / `n8n-server` | `5678` | [https://localhost:5678](https://localhost:5678) | *(Internal / LAN only)* | Reset via `docker exec -it n8n-server n8n user-management:reset` |
| **CDE Gold Explorer & BACnet Adapter** | `cde-datamart-etl` | `8090` | • [http://localhost:8090/](http://localhost:8090/)<br>• [http://localhost:8090/catalog](http://localhost:8090/catalog) | Proxied via Kong `:8088` | Kong Key: `cde_live_demo_2026_key` (Data Mart)<br>BACnet Key: `zaarr-bacnet-gw01-key-2026` |
| **CDE Smart Building Vertical API** | `cde-building-api` | `8095` | • [http://localhost:8095/docs](http://localhost:8095/docs)<br>• [http://localhost:8095/health](http://localhost:8095/health) | Proxied via Kong `:8088` (`/v1/*`) | Kong Key: `cde-building-power-key-2026`<br>Standard Webhooks HMAC (`whsec_...`) |
| **PostgreSQL Data Mart DB** | `cde-datamart-db` | `5433` | `localhost:5433` (`cde_datamart`) | *(Internal / LAN only)* | `cdeadmin` / `cdepassword123` |
| **MinIO Object Storage Console** | `cde-minio` | `9001` *(S3: `9000`)* | [http://localhost:9001](http://localhost:9001) | *(Internal / LAN only)* | `cdeadmin` / `cdepassword123` |
| **Mosquitto MQTT (TCP & WebSockets)** | `cde-mosquitto` | `1883` *(TCP)*<br>`9002` *(WS)* | `mqtt://localhost:1883`<br>`ws://localhost:9002` | **`wss://isems-office-cde-mq.somesolutions.xyz:443`** | • Publisher: `cde-publisher` / `CdePub!4mT#8nW2xV9kJ6p`<br>• Subscriber: `client_alarms` / `alarmpass123`<br>• Building Vertical: `school-power-pub` (pub), `cde-building-sub` (sub), `dt-power-sub` (read-only DT sub for `schools/+/power/#`, `schools/+/access/#`, `signage/#`) |
| **Cedalo MQTT Management UI** | `cde-mq-ui` | `8089` | [http://localhost:8089](http://localhost:8089) | **[https://isems-office-cde-celado.somesolutions.xyz/](https://isems-office-cde-celado.somesolutions.xyz/)** | `admin` / `MmcUi!7bY#3cF9qH5sL2dE` *(Local default: `cdepassword123`)* |
| **Grafana BI & Monitoring** | `cde-grafana` | `3000` | • [Security Data Mart](http://localhost:3000/d/cde-security-datamart)<br>• [Smart Building Data Mart](http://localhost:3000/d/cde-smart-building-datamart) | *(Internal / LAN only)* | `admin` / `cdepassword123` |
| **Prometheus TSDB** | `cde-prometheus` | `9090` | [http://localhost:9090](http://localhost:9090) | *(Internal / LAN only)* | No login required locally |
| **Kibana & Elasticsearch** | `cde-kibana` / `cde-elasticsearch` | `5601` / `9200` | [http://localhost:5601](http://localhost:5601) | *(Internal / LAN only)* | Local ELK Stack |

> **Verified Live Environments:**
> - **Cloudflare Production (Linux):** REST `https://isems-office-cde.somesolutions.xyz` · MQTT WSS `wss://isems-office-cde-mq.somesolutions.xyz:443` ([Quick Guide](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide.md) · [Linux Fresh Setup](file:///c:/Projects/cde/docs/fresh-server-deployment-linux.md))
> - **Fresh Windows LAN Server (`192.168.1.9`):** REST `http://192.168.1.9:8088` · MQTT WS `ws://192.168.1.9:9002` ([LAN Quick Guide](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide-192.168.1.9.md) · [Windows Fresh Setup](file:///c:/Projects/cde/docs/fresh-server-deployment-windows.md))
> - **Reloading `building/.env`:** Whenever `building/.env` changes, run `docker compose -f building/docker-compose.yml up -d` (`docker restart` retains old environment variables).

---

## 4. Production Integration Pipelines

### 4.1 Pipeline 1: BACnet Edge Gateway (`zaarr-bacnet-gw-01` @ MITEC) $\rightarrow$ CDE $\rightarrow$ iMOPS & Medallion Lakehouse
Full guide: **[docs/bacnet-integrate-setup.md](file:///c:/Projects/cde/docs/bacnet-integrate-setup.md)**

![BACnet Edge to iMOPS Lakehouse Pipeline](presentation/5.%20Optergy%20P864%20BACnet%20to%20Brick%20Lakehouse%20Pipeline.png)

* **Site:** `Malaysia International Trade and Exhibition Centre` (Optergy P864 controller `device_id: 864077`, 12 sensors: 5 continuous wireless environmental points `AI-101`, `AI-102`, `AV-27126`, `AI-201`, `AI-202` + 7 safety/security dry contacts `BI-1`..`BI-7`).
* **Kong Gateway Service:** `cde-bacnet-adapter-service` (`X-API-Key: zaarr-bacnet-gw01-key-2026`, `600 req/min` rate limit).
* **Inbound Endpoints (via Cloudflare Tunnel `https://isems-office-cde.somesolutions.xyz` or `:8088`):**
  * `POST /api/v1/bacnet/telemetry` — Returns `202 Accepted` in `<5ms`, normalizes the 12 sensor points, forwards to iMOPS (`POST http://192.168.50.197:13000/api/v1/sensors/bacnet/updates`), and archives across Bronze/Silver/Gold in MinIO & PostgreSQL.
  * `POST /api/v1/bacnet/devices` — Caches controller health state, forwards connectivity changes to iMOPS (`POST /api/v1/sensors/bacnet/controller-status`), and upserts `silver.bacnet_controllers`.
  * `GET /api/v1/bacnet/status` — Live JSON view of adapter metrics, PostgreSQL row counts, controller state, and all 12 sensors.
* **Setup & Test Scripts:**
  ```bash
  # Provision Kong routes & set outbound iMOPS IP:
  ./apigw/scripts/setup_bacnet_ingestion.sh 192.168.50.197:13000
  ```
  ```powershell
  # Run automated 4-step verification test:
  .\apigw\scripts\test_bacnet_ingestion.ps1 -GatewayBaseUrl "https://isems-office-cde.somesolutions.xyz"

  # Clear BACnet test data across PostgreSQL + MinIO + Memory:
  .\apigw\scripts\clear_bacnet_data.ps1
  ```

---

### 4.2 Pipeline 2: Proscalar Access Control & Fire Alarms $\rightarrow$ Kong WAF $\rightarrow$ n8n $\rightarrow$ iMOPS & Brick KG
Full guides: **[apigw/docs/implement_waf_features.md](file:///c:/Projects/cde/apigw/docs/implement_waf_features.md)** and **[n8n/readme.md](file:///c:/Projects/cde/n8n/readme.md)**

![Proscalar Access Control & Fire — Brick Ontology & Cross-Vertical Root-Cause Pipeline](presentation/4.%20Proscalar%20Brick%20Ontology%20%26%20Cross-Vertical%20Pipeline.png)

* **Kong Gateway Service:** `imops-proscalar-n8n-service` (`POST /api/proscalar/webhook` $\rightarrow$ `http://n8n-server:5678/webhook/proscalar`).
* **Redis WAF Penalty Box (`kong-redis`):** Enforces a sliding burst limit (`30` requests per `10s` window in `waf:rate:<ip>`) and locks out offending IPs for `60s` (`waf:ban:<ip>`, returning `429 Too Many Requests` at the edge), with a `100ms` fail-open timeout so life-safety alarms are never dropped.
* **n8n Orchestration (`:5678`):**
  * **Webhook Pipeline (`proscalar_ingestion_workflow.json`):** Classifies Proscalar event codes (`12008` Fire Cluster, `5002` Door Forced Open, `4001` Reader Tamper, `1000` Power Fail), suppresses routine door codes (`5001, 5002, 5003, 8000`) during office hours (Mon–Fri 09:00–17:00), and forwards critical incidents to iMOPS (`POST /api/incidents/monitor`).
  * **TPI Door Census Poll (`proscalar_door_poll_workflow.json`):** Periodically polls the Proscalar TPI API and posts door census snapshots to iMOPS (`POST /api/proscalar/access-snapshot`).

---

### 4.3 Pipeline 3: SICC (`SOV @ 38ALT`) & DORS Video Analytics Cameras $\rightarrow$ Kong $\rightarrow$ iMOPS & Vizzio 3D Digital Twin
Full guides: **[apigw/docs/VA_SICC_Kong_Gateway_Implementation.md](file:///c:/Projects/cde/apigw/docs/VA_SICC_Kong_Gateway_Implementation.md)** and **[apigw/docs/VA_DORS_Kong_Gateway_Implementation.md](file:///c:/Projects/cde/apigw/docs/VA_DORS_Kong_Gateway_Implementation.md)**

![SICC Video Analytics — Brick Ontology, Knowledge Graph & Digital Twin Pipeline](presentation/3.%20SICC%20Brick%20Ontology%20KG%20%26%20Digital%20Twin%20Pipeline.png)

* **Inbound VA Camera Translation (`imops-sicc-incident-service` & `imops-dors-incident-service`):**
  * Exposes 21 SICC camera routes (`/va/sov-38alt-...`) and 4 DORS camera routes (`/va/dors-...`).
  * Authenticates cameras at the perimeter (`basic-auth`), enforces rate-limiting (`60 req/min`), and runs a serverless Lua Request Translator that converts `GET/POST` triggers into structured iMOPS JSON payloads with live Unix timestamps (`POST /api/incidents/monitor`).
* **Outbound Vizzio 3D Digital Twin Serving (`imops-twin-rest-service` & `imops-twin-realtime-service`):**
  * Serves `/api/visualization/*` (`/hierarchy`, `/device-health`, `/incidents`, `/sla`) and real-time WebSocket/Socket.IO streams (`/ws` and `/socket.io`) through Kong Gateway.

---

### 4.4 Pipeline 4: CDE Message Queue (`MQ/` — Mosquitto 2 + Cedalo Management Center)
Full manual: **[MQ/production_mq_manual.md](file:///c:/Projects/cde/MQ/production_mq_manual.md)** and **[MQ/readme.md](file:///c:/Projects/cde/MQ/readme.md)**

* **Broker (`cde-mosquitto`):** Exposes internal TCP MQTT (`:1883`) for `n8n` / CDE services and MQTT over WebSockets (`:9002` $\rightarrow$ `wss://isems-office-cde-mq.somesolutions.xyz:443`) for external subscribers.
* **Cedalo Admin Web UI (`cde-mq-ui` on `:8089`):** Accessible at **[https://isems-office-cde-celado.somesolutions.xyz/](https://isems-office-cde-celado.somesolutions.xyz/)** (`admin` / `MmcUi!7bY#3cF9qH5sL2dE`) to manage per-topic Roles (`subscribePattern` / `publishClientSend`) and Client credentials in real time with deny-by-default Zero-Trust ACLs.
* **Quick Commands:**
  ```bash
  # Deploy Mosquitto + Cedalo UI & create client_alarms subscriber:
  cd /opt/cde/MQ
  ./scripts/deploy_mq.sh
  ./scripts/setup_client_alarms.sh
  ```
  ```powershell
  # Subscribe & Publish over Cloudflare Tunnel (WSS):
  cd C:\Projects\cde\MQ
  uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --tls -u client_alarms -p alarmpass123 -t "cde/alarms/#"
  uv run scripts\test_pubsub.py pub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u cde-publisher -p "CdePub!4mT#8nW2xV9kJ6p" -t "cde/alarms/critical" -m "hello-from-cloudflare-tunnel"
  ```

---

### 4.5 Pipeline 5: Smart Building Vertical (Brick Ontology, Knowledge Graph, Power, Optergy BACnet, Proscalar & SICC VA)
Full guides: **[building/README.md](file:///c:/Projects/cde/building/README.md)**, **[building/VERIFICATION_GUIDE.md](file:///c:/Projects/cde/building/VERIFICATION_GUIDE.md)**, **[Building_Vertical_Data_and_API_Architecture.md](file:///c:/Projects/cde/docs/Data%20Ontology/Building_Vertical_Data_and_API_Architecture.md)**, and **[Optergy_P864_Brick_CDE_Architecture.docx](file:///c:/Projects/cde/presentation/Optergy_P864_Brick_CDE_Architecture.docx)**

![CDE Smart Building Vertical — Optergy P864 BACnet to Brick Ontology & Medallion Lakehouse Pipeline](presentation/5.%20Optergy%20P864%20BACnet%20to%20Brick%20Lakehouse%20Pipeline.png)

* **Brick Ontology & Knowledge Graph (`ontology` & `kg`):** SHACL-validated Brick Schema v1.4 models across 6 `.ttl` files (`building_schema.ttl` for `SCH042` Power, `optergy_bacnet.ttl` for MITEC Optergy P864's 12 BACnet sensors, `proscalar_access_fire.ttl` for Proscalar Access & Fire, `sicc_video_analytics.ttl` for SICC `SOV @ 38ALT` 18 cameras / 21 VA points, `niagara_moe_schools.ttl` for MoE Boys & Girls Schools Power/Fire, and `hikvision_moe_access.ttl` for MoE HikCentral Access Doors) synced via `sync_brick_mapping.py` into PostgreSQL `ontology.brick_entity_mapping`, `kg.nodes`, `kg.edges`, and MinIO `s3://lake-curated/building/dim_brick_entities.parquet`.
* **Kong Gateway Service:** `cde-building-power-service` (`X-API-Key: cde-building-power-key-2026`, `600 req/min`, CORS with `GET, POST, PUT, OPTIONS`, raw-body passthrough for Standard Webhooks HMAC-SHA256) proxying `/v1/power-events`, `/v1/niagara`, `/v1/schools`, `/v1/hikvision`, `/v1/signage`, `/v1/proscalar`, `/v1/sicc`, `/v1/sensors`, `/v1/datamart/*`, `/v1/kg/*`, and `/v1/etl/*` to `cde-building-api:8095`.
* **Zero-Disruption Multi-Vertical Enrichment:** Existing Optergy (`/api/v1/bacnet/telemetry`), Proscalar (`/api/proscalar/webhook` → n8n → iMOPS), and SICC VA (`/va/sov-38alt-*` → iMOPS → Vizzio Digital Twin) pipelines stay 100% unchanged; `POST /v1/etl/run-bacnet`, `POST /v1/proscalar/events`, and `POST /v1/sicc/events` enrich telemetry with Brick URIs/classes into `smart_building.*` and correlate cross-vertical faults (`DB-2A POWER_LOSS` → Proscalar `1000`/`4001`, SICC same-zone `SMOKING` → `FIRE`, and `SOV-DB-L1 POWER_LOSS` → `SOV-NVR-01` → Camera outages) via `GET /v1/kg/correlations`.
* **Live Streaming & Hot Path:** Subscribes to `cde-mosquitto` (`schools/+/power/+/events`), publishes real-time Digital Twin updates to `schools/+/power/#`, `schools/+/access/#`, and `signage/#`, isolates `simulated: true` events (`X-Simulated: true`) from production alerts/Gold rollups, pushes enriched events to Redis Streams (`kong-redis:6380`, DB `2`), and visualizes telemetry on Grafana (`http://localhost:3000/d/cde-smart-building-datamart`).
* **Quick Commands (PowerShell):**
  ```powershell
  # Deploy cde-building-api (:8095), apply 5-schema DDL & sync all Brick .ttl models:
  .\building\scripts\deploy_building.ps1 -EnableMqtt

  # Provision Kong routes (:8088) & Mosquitto Dynamic Security ACLs (power, access & signage):
  .\apigw\scripts\setup_building_power.ps1
  .\MQ\scripts\setup_building_power_acl.ps1

  # Run automated pytest suite (26 tests: Power/Brick/ETL, Niagara, Hikvision & Navori):
  uv run --project building pytest -v
  ```

---

### 4.6 Pipeline 6: Centralized ELK Observability & CR2 SIEM Kafka Integration (`elk/` + `connectors/`)
Full guides: **[elk/readme.md](file:///c:/Projects/cde/elk/readme.md)**, **[connectors/readme.md](file:///c:/Projects/cde/connectors/readme.md)**, and **[CR2_SIEM_INTEGRATION_PLAN.md](file:///c:/Projects/cde/connectors/CR2_SIEM_INTEGRATION_PLAN.md)**

![CDE Centralized ELK Stack & CR2 SIEM Kafka Integration Architecture](presentation/8.%20CDE%20ELK%20%26%20CR2%20SIEM%20Integration%20Architecture.png)

* **Zero-Agent Ingestion:** Kong streams structured JSON directly to Logstash (`:5000`), `cde-building-api` pushes real-IP/user CR2 audit events directly to Logstash (`:5001`), and host-level collectors (`cde-filebeat` `:5044` on Linux / `cde-docker-log-streamer` on Windows Docker Desktop) stream `imops-*`, `n8n-*`, `kong-*`, and `cde-*` container logs without embedding agents inside apps.
* **Isolated Multi-Pipeline Logstash (`pipelines.yml`):**
  * **Pipeline 1 (`main`):** Indexes full raw logs into local Elasticsearch (`cde-kong-logs-*`, `cde-imops-logs-*`, `cde-n8n-logs-*`, `cde-system-logs-*`, `cde-cr2-audit-*`) for Kibana (`http://localhost:5601`).
  * **Pipeline 2 (`cr2-siem`):** Backed by a **512 MB persistent disk queue** (`cde_logstash_data`), transforms logs via `cr2_siem_filter.rb` into CR2's strict 9-field JSON schema (`login`, `admin_change`, `api_call`, `data_access`, `error`, `alert_sent`), redacts tokens/passwords/API keys/cookies, and ships via `SASL_SSL` / `SCRAM-SHA-512` / `acks=all` to `cr2.in.cde-kafka` (or local staging `cr2_events.jsonl` when `CR2_SIEM_PIPELINE=cr2_siem_staging.conf`).
* **Onboarding CLI (`connectors/send_cr2_log.py`):** Generates 25 masked CDE samples (`samples/cr2_masked_samples_25.jsonl`), validates schemas/secret-leak rules, checks TCP + TLSv1.3 (`--check-network`), and delivers verified test events (`--test`).

---

### 4.7 Pipeline 7: MoE Niagara BMS Power & Fire Monitoring (`D15.1`–`D15.5`) $\rightarrow$ CDE $\rightarrow$ Digital Twin
Full guides: **[niagara-vendor-quick-guide.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/niagara-vendor-quick-guide.md)** and **[niagara-implementation.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/niagara-implementation.md)**

![Niagara Power & Fire Digital Twin Pipeline](presentation/9.%20Niagara%20power%20status%20digital%20twin%20pipeline.png)

* **Single Webhook Ingestion (`POST /v1/niagara/power-status`):** Accepts Niagara real-time 8-point school snapshots (`Main_SCECO_Input_L1..L3`, `UPS_Output_L1..L3`, `Fire_Alarm_Status`, `Fire_Alarm_Panel_Power_Status`), dynamic custom vendor points (`MOE-*-EXT-*`), standalone alarm payloads, and concatenated `{RealTime}{Alarm}` JSON streams / NDJSON (`JSONDecoder.raw_decode`), mapped to `MOE_BOYS_SCHOOL` and `MOE_GIRLS_SCHOOL` via `building/ontology/niagara_moe_schools.ttl`.
* **Dual-Key Alarm Correlation & Operator Ack (`D15.1.3` / `D15.3`):** Correlates Niagara `Offnormal -> Acked -> Normal` lifecycles by `alarm_uuid` + `sensor_id`/Brick URI with automatic `duration_seconds` calculation in `raw.niagara_alarm_events` & `silver.niagara_alarms`.
* **Digital Twin REST & Live MQ:**
  * `GET /v1/schools/{school_id}/power-status` & `GET /v1/schools/power-status` — Pre-grouped `panels` (`mains`, `ups_output`, `fire_alarm_panel` with `since`), `data_room` (`PMS01 · GF electrical and server room`), and `recent_status_changes[]` timeline.
  * `GET /v1/niagara/alarms` — Grouped `open_sources[]` (`open_sources_count`, `open_alarms_count`, `unacked_count`) tagged with `point_label`, `panel_group`, `alert_category`, `priority` (`P1`), `detected_by: "Niagara"`, and `?panel_group=` / `?alert_category=` filters.
  * `POST /v1/niagara/alarms/{alarm_uuid}/ack` & `POST /v1/niagara/alarms/ack-all` — Operator acknowledgement broadcast live over MQTT `schools/{school_id}/power/alarms` + `schools/{school_id}/power/status` and audited to CR2 SIEM.

---

### 4.8 Pipeline 8: MoE HikCentral Pro Access Control $\rightarrow$ CDE $\rightarrow$ Digital Twin
Full guides: **[hikvision-vendor-quick-guide.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-vendor-quick-guide.md)**, **[hikvision-event-subscription-guide.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-event-subscription-guide.md)**, and **[hikvision-implementation.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-implementation.md)**

![HikCentral Pro Access Control Digital Twin Pipeline](presentation/10.%20HikCentral%20Access%20Control%20Digital%20Twin%20Pipeline.png)

* **Webhook Ingestion (`POST /v1/hikvision/events/{school_id}` & `/v1/hikvision/events`):** Parses HikCentral OpenAPI v3.1.1 `OnEventNotify` batches (`ability: "event_acs"`), deduplicates by `eventId`, masks card numbers for PII compliance (`****1872`), enriches doors via `building/ontology/hikvision_moe_access.ttl`, persists across `raw.hikvision_events` / `silver.fact_hikvision_events` / `silver.door_latest_status` / `smart_building.gold_hikvision_access_rollups`, and broadcasts live to MQTT `schools/{school_id}/access/#`.
* **Section A.3 Event Subscription Registration (`HikCentralClient`):** Built-in AK/SK HMAC-SHA256 client (`building/src/hikvision_client.py`) supports registering, inspecting, and removing HikCentral `eventSubscriptionByEventTypes` webhooks (documented step-by-step in [hikvision-event-subscription-guide.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/hikvision-event-subscription-guide.md)).
* **Digital Twin Read APIs:** `GET /v1/hikvision/doors/status` (fleet & per-school door state) and `GET /v1/hikvision/events` (filterable by school, door, category, and severity).

---

### 4.9 Pipeline 9: MoE Navori QL SaaS Digital Signage (`D16.1`–`D16.2`) $\rightarrow$ CDE $\rightarrow$ Digital Twin
Full guide: **[navori-implementation-guide.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/navori-implementation-guide.md)**

![Navori QL SaaS Digital Signage Digital Twin Pipeline](presentation/11.NavoriQL%20Digital%20Signage%20Pipeline.png)

* **Fleet-Wide 60s Background Poller (`NAVORI_ENABLED=true`):** School-agnostic poller inside `cde-building-api` (`building/src/navori_client.py` + `navori_adapter.py`) pulls live player health, alerts, and playlist metadata from `https://saas.navori.com` every `60s` with Change-of-Value (COV) diffing, automatic expired-token refresh (`INVALID_TOKEN` / `NOT_AUTHORIZED`), `.NET 0001-01-01` normalization (`NEVER_CONNECTED`), and GPS coordinate extraction from both `Latitude`/`Longitude` and Navori `Address` (`"24.7136, 46.6753"`).
* **All 8 Navori QL v2.25 APIs Verified Live:** `GetToken`, `GetGroups`, `GetPlayers`, `GetPlayersById`, `GetPlaylists`, `GetPlaylistsById`, `GetReportingDetails` (`Asia/Riyadh` daily playback log), and guarded `TriggerContent` (`Once` / `Release`, returning `"Status": "SUCCESS"`).
* **Digital Twin APIs & Live MQ (`signage/#`):**
  * **All Screens (`D16.1`):** `GET /v1/signage/players` & MQ `signage/status` (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`, `?floor=` filter).
  * **Single-Click Screen Modal (`D16.2`):** `GET /v1/signage/players/{player_id}` calls live `GetPlayersById` + `GetReportingDetails` and returns `screen_card`, ordered `playlist_loop` (`Playing` / `Next` / `In the loop`), `active_playlist_contents`, `live_alerts`, `today_alert_messages`, and `playback_today`.
  * **Slide Preview Cache, Metadata & Guarded Control:** MinIO-backed slide preview upload/serving (`POST/GET /v1/signage/playlists/{playlist_id}/preview`, offline players return `preview_url: null` $\rightarrow$ `NO SIGNAL`), LLD screen metadata overlay (`PUT /v1/signage/players/{player_id}/metadata`), guarded trigger (`POST /v1/signage/players/{player_id}/trigger`), DT-local alert acknowledgement (`POST /v1/signage/players/{player_id}/ack-alert`), on-demand sync (`POST /v1/signage/sync`), and event timeline (`GET /v1/signage/events`).

---

### 4.10 Digital Twin Simulators, Fresh Server Deployment & 12-Test Live UAT
* **Standalone Browser Digital Twin Simulators** (with built-in Cloudflare Production, Local Docker/Kong & LAN presets):
  * **[power_digital_twin_simulator.html](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/power_digital_twin_simulator.html)** — Live Niagara Power & Fire schematic, D15 Open Alarm Sources with one-click `Ack` / `Ack All`, HikCentral Pro Doors, and Navori fleet KPIs over REST + MQTT WebSockets.
  * **[signage_digital_twin_simulator.html](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/signage_digital_twin_simulator.html)** — Dark Leaflet GPS interactive map plotting pinned Navori players, floor tabs, authenticated MinIO slide preview tiles, single-click `D16.2` inspection/trigger modal, and live `signage/#` WebSocket updates.
* **Integration & Deployment Runbooks:**
  * **Digital Twin Quick Guides:** [Cloudflare Production](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide.md) ([PDF](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/Digital_Twin_CDE_Integration_Quick_Guide.pdf)) · [LAN `192.168.1.9`](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide-192.168.1.9.md) ([PDF](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/digital-twin-cde-quick-guide-192.168.1.9.pdf))
  * **Fresh Server Deployment Guides:** [Windows Server + Docker Desktop](file:///c:/Projects/cde/docs/fresh-server-deployment-windows.md) ([PDF](file:///c:/Projects/cde/docs/fresh-server-deployment-windows.pdf)) · [Ubuntu / Debian Linux](file:///c:/Projects/cde/docs/fresh-server-deployment-linux.md) ([PDF](file:///c:/Projects/cde/docs/fresh-server-deployment-linux.pdf))
  * **Live Verification:** All 12 end-to-end UAT scenarios documented and passed in **[cde-uat-test-playbook.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/cde-uat-test-playbook.md)** ([PDF](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/cde-uat-test-playbook.pdf)), alongside **[testing-and-reset-scripts.md](file:///c:/Projects/cde/docs/3rd%20Party%20Integrations/testing-and-reset-scripts.md)** and `26/26` automated `pytest` checks.

---

## 5. CDE Medallion Data Lakehouse (MinIO S3 + PostgreSQL Data Mart)

The CDE platform implements a **3-Tier Medallion Data Lakehouse** plus **Semantic Ontology (`ontology`) & Knowledge Graph (`kg`)** layers across **MinIO Object Storage (`http://localhost:9001`)** and **PostgreSQL (`cde-datamart-db :5433`)**:

| Medallion / Semantic Zone | MinIO Bucket (`:9000` / `:9001`) | PostgreSQL Schema & Tables (`:5433`) | Purpose |
| :--- | :--- | :--- | :--- |
| **0. Ontology & Knowledge Graph** | **`s3://lake-curated/building/`**<br>• `dim_brick_entities.parquet` | **`ontology.*` & `kg.*`**<br>• `ontology.brick_entity_mapping`<br>• `kg.nodes` & `kg.edges` | SHACL-validated Brick v1.4 sensor-to-URI lookup across all 6 ontology `.ttl` models (`SCH042` Power, MITEC Optergy BACnet, Proscalar Access/Fire, SICC `SOV_38ALT` VA, MoE Niagara Power/Fire & MoE HikCentral Access) and recursive SQL multi-hop impact & root-cause graph. |
| **1. Bronze (Raw)** | **`s3://lake-raw/`**<br>• `imops/dt=YYYY-MM-DD/*.json.gz`<br>• `bacnet/telemetry/dt=YYYY-MM-DD/*.json.gz`<br>• `bacnet/devices/dt=YYYY-MM-DD/*.json.gz`<br>• `building/power/dt=YYYY-MM-DD/*.json.gz`<br>• `building/proscalar/dt=YYYY-MM-DD/*.json.gz`<br>• `building/sicc_va/dt=YYYY-MM-DD/*.json.gz`<br>• `building/hikvision/dt=YYYY-MM-DD/*.json.gz`<br>• `building/signage/dt=YYYY-MM-DD/*.json.gz` | **`raw.*`**<br>• `raw.imops_api_payloads`, `imops_ingestion_manifest`, `etl_watermarks`<br>• `raw.power_events` *(idempotency `(source, event_id)` + quarantine DLQ)*<br>• `raw.niagara_alarm_events`<br>• `raw.hikvision_events`<br>• `raw.signage_snapshots`<br>• `raw.proscalar_events`<br>• `raw.sicc_va_events` | Immutable compressed `.json.gz` backups of every polled/pushed payload + CloudEvents/eventId deduplication, Niagara alarm transitions, signage snapshots & unmapped sensor quarantine. |
| **2. Silver (Curated)** | **`s3://lake-curated/`**<br>• `security/dt=YYYY-MM-DD/*.json`<br>• `bacnet/dt=YYYY-MM-DD/latest_sensors.json`<br>• `building/power/events/dt=YYYY-MM-DD/*.parquet`<br>• `building/proscalar/events/dt=YYYY-MM-DD/*.parquet` | **`silver.*`**<br>• `silver.dim_location`, `dim_device`, `dim_incident_type`<br>• `silver.fact_incidents_current` & `fact_incident_state_history`<br>• `silver.bacnet_controllers` & `bacnet_sensor_history`<br>• `silver.fact_power_events`, `sensor_latest_status` & `niagara_alarms`<br>• `silver.fact_hikvision_events` & `door_latest_status`<br>• `silver.signage_players_latest`, `signage_playlists`, `signage_events`, `signage_alert_acks`, `signage_player_metadata` & `signage_playlist_previews`<br>• `silver.fact_proscalar_events` & `fact_sicc_va_events` | Cleaned, conformed Star Schema with MTTA/MTTR/SLA flags, BACnet sensor history, Brick-enriched Niagara Power/Alarms, HikCentral Doors, Navori Signage fleet/metadata/previews, Proscalar Access/Fire & SICC VA event history, and O(1) latest status. |
| **3. Gold (Published)** | **`s3://lake-publish/`**<br>• `mart_security/*.json` & `.csv`<br>• `signage/previews/*` *(cached slide preview images)*<br>• `building_datamart/granularity=HOURLY\|DAILY/school_id=*/rollups.parquet`<br>• `building_datamart/subsystem=bacnet/.../rollups.parquet`<br>• `building_datamart/subsystem=proscalar/.../rollups.parquet`<br>• `building_datamart/subsystem=sicc_va/.../rollups.parquet` | **`mart_security.*`** *(Security Vertical)*<br>• `dm_daily_site_kpis`, `dm_incident_hotspots`, `dm_sla_compliance`, `dm_device_reliability`, `dm_bacnet_sensors`<br>**`smart_building.*`** *(Building Vertical)*<br>• `gold_building_telemetry_rollups`<br>• `gold_bacnet_telemetry_rollups`<br>• `gold_proscalar_telemetry_rollups`<br>• `gold_sicc_va_rollups`<br>• `gold_hikvision_access_rollups`<br>• `gold_cross_vertical_correlations` | Powers the **Gold Web Explorer (`:8090/`)**, **Kong Security & Smart Building REST APIs (`:8088`)**, **Digital Twin Simulators**, and **Grafana BI Dashboards** (`cde-security-datamart` & `cde-smart-building-datamart`). |

---

## 6. `dat-shift AI` — Cognitive-Predictive AI & Intelligent Work Orders Roadmap

Full specification & 4-phase implementation plan: **[docs/predictive + cognitive.md](file:///c:/Projects/cde/docs/predictive%20+%20cognitive.md)**

![dat-shift AI Roadmap Infographic](presentation/6.%20dat-shift%20AI%20Roadmap%20Infographic.png)

1. **Phase 1 — Agentic Onboarding & Asset Topology (`Understand & Curate`):**
   * Standard Brick/Haystack point mapping, Parent-Child dependency graph (`silver.dim_asset_profile`, e.g., `PoE Switch` $\rightarrow$ `CCTV Cameras`), interactive SVG floor-plan & schematic drawings (`silver.dim_working_drawings`), spare-parts readiness (`mart_security.dm_spare_parts_readiness`), and RBAC secret masking (`••••••••`) with reveal audit logging (`mart_security.audit_secret_access_log`).
2. **Phase 2 — Real-Time Topological Fault Correlation & Predictive Risk Engine (`Predict`):**
   * Traces simultaneous child symptoms to a single upstream root cause (`mart_security.dm_correlated_faults`) with bi-directional iMOPS sync, and computes explainable contextual risk scores (`0–100`) in `mart_security.dm_predictive_risk_scores` prioritizing `LIFE_SAFETY` and `MISSION_CRITICAL` assets.
3. **Phase 3 — Cognitive AI Assistant & 8-Part Intelligent Work Orders (`Explain & Act`):**
   * Natural-language operational Q&A, on-demand visual chart/report builder, and human-approved **8-Part Intelligent Work Orders** (Right Responder, RBAC-Masked Device Profile, Working Drawings, Diagnosis & Evidence, Recommended Preparation, Troubleshooting Steps, Closure Criteria, and Learning Loop).
4. **Phase 4 — Field Responder Mobile App & Closed-Loop Learning (`Verify & Learn`):**
   * Mobile PWA companion (`/responder`) with an AI-assisted field troubleshooting chatbot, live equipment recovery verification, and field resolution capture that feeds back into the cognitive learning loop.

---

## 7. Unified CDE Master Portal & Logto SSO (`portal/`)

Implemented in **[`portal/`](file:///c:/Projects/cde/portal/readme.md)** (`cde-portal` on `http://localhost:8888`) to consolidate all CDE subsystems (`:8002`, `:5678`, `:8090`, `:8089`, `:9001`, `:3000`, `:5601`) into a single pane of glass:

* **1. Centralized Service Launchpad & Navigation Shell *(Implemented)*:**
  * Single landing dashboard linking (and optionally embedding via multi-tab Workspace iframes) every CDE sub-service:
    * **API Gateway & Security:** Kong Manager UI (`:8002`), Kong Proxy (`:8088`) & Redis WAF Store (`:6380`)
    * **Workflow Orchestration:** n8n Automation Studio (`:5678` — iFrame-ready via `SameSite=None; Secure`)
    * **Message Queue (`MQ`):** Cedalo MQTT Management Center (`:8089` / `isems-office-cde-celado.somesolutions.xyz`) & Mosquitto MQTT/WSS (`wss://isems-office-cde-mq.somesolutions.xyz`)
    * **Data Lakehouse & Catalog:** Gold Data Mart Web Explorer (`:8090/`), Data Catalogue & API Key Portal (`:8090/catalog`), MinIO Object Browser (`:9001`), and PostgreSQL (`:5433`)
    * **Edge Ingestion Adapters:** Live BACnet Adapter Status (`/api/v1/bacnet/status`) and iMOPS Platform (`:13000`)
    * **Observability & Logs:** Grafana BI & Infra Dashboards (`:3000`), Prometheus (`:9090`), Kibana (`:5601`), and Elasticsearch (`:9200`)
* **2. Live Sub-Service Health & Heartbeat Matrix *(Implemented)*:**
  * Real-time green/amber/red status badges polling `/health`, Kong `:8001/status`, Mosquitto `:1883`/`:9002` (TCP + WebSocket 101), MinIO `:9000/minio/health/live`, PostgreSQL `:5433`, and active Cloudflare Tunnels via `/api/health`.
* **3. Environment-Aware URL Switching (Local / LAN / Cloudflare Tunnel) *(Implemented)*:**
  * Automatically detects and toggles service links between local (`localhost:<port>`), LAN (`<LAN_IP>:<port>`), and public Cloudflare Tunnel URLs (`https://isems-office-cde*.somesolutions.xyz`).
* **4. Unified SSO & Role-Based Access Control (RBAC) via Logto (OIDC / OAuth 2.0) *(Implemented & Active in `portal/`)*:**
  * Self-hosted **Logto** (`cde-logto` on `:3001` OIDC / `:3002` Admin Console + `cde-logto-db` PostgreSQL) deployed alongside the **Go 1.23** `cde-portal` backend with active OIDC Authorization Code + PKCE (`S256`) login (`/login`, `/auth/login`, `/auth/callback`, `/auth/logout`), provisioned `CDE Master Portal` app, 5 RBAC roles (`ADMIN`, `SENIOR_ENGINEER`, `OPERATOR`, `FIELD_RESPONDER`, `EXTERNAL_PARTNER`), and default portal admin user (`admin` / `CdeAdmin!2026`). Full guide in [portal/readme.md](file:///c:/Projects/cde/portal/readme.md).

---

## 8. Brick Ontology Delivery Status & Next-Stage Roadmap (Prioritized)

### Completed Brick Ontology & Knowledge Graph Phases
- ✅ **Phase 1 — Building Vertical Core & Power Monitoring:** `building_schema.ttl` (`SCH042`), SHACL validator, PostgreSQL `ontology`/`kg`/`raw`/`silver`/`smart_building` schemas, Standard Webhooks CloudEvents 1.0 API, and Medallion ETL.
- ✅ **Phase 2 — Live Infrastructure Wiring & Grafana BI:** Containerized `cde-building-api` (`:8095`), Kong Gateway `/v1/*` routes, Mosquitto Dynamic Security ACLs, Redis Streams hot-path bridge, and auto-provisioned `cde-smart-building-datamart` Grafana dashboard.
- ✅ **Phase 3A — Optergy P864 BACnet Brick Onboarding:** `optergy_bacnet.ttl` (MITEC `device_id: 864077`, 12 points), `etl/bacnet_to_smart_building.py`, `smart_building.gold_bacnet_telemetry_rollups`, zero changes to Optergy ingestion.
- ✅ **Phase 4 — Proscalar Access Control & Fire Brick/KG + Cross-Vertical Fault Correlation:** `proscalar_access_fire.ttl` (6 Proscalar points + `DB-2A FEEDS OT-CTR-MAIN GATE -> CV485` & `OT-CTR-DOOR 1` edges), `etl/proscalar_to_smart_building.py`, `POST /v1/proscalar/events`, `GET /v1/kg/correlations`, Postman requests #15–#19, Grafana Panels 15–16, zero changes to Proscalar → n8n → iMOPS pipeline.
- ✅ **Phase 5 — SICC Video Analytics (VA) Brick & KG Onboarding:** `sicc_video_analytics.ttl` (full `SOV @ 38ALT` spatial tree `L1`–`L6`, Rooftop & Exterior Perimeter; 18 `brick:Surveillance_Camera` units; all **21 VA detection points** + `SOV-DB-L1 -> SOV-NVR-01 -> 18 Cameras` topology), `etl/sicc_to_smart_building.py`, `POST /v1/sicc/events`, `POST /v1/etl/run-sicc`, `GET /v1/datamart/sicc/SOV_38ALT/summary`, same-zone (`SMOKING -> FIRE`) & 2-hop Power-to-CCTV correlation, Kong `/v1/sicc` route, Postman #20–#24, Grafana Panels 17–18, zero impact on live Kong → iMOPS → Vizzio Digital Twin WebSocket.
- ✅ **Phase 6 — MoE Niagara Power & Fire Monitoring (`D15.1`–`D15.5`):** `niagara_moe_schools.ttl` (`MOE_BOYS_SCHOOL` & `MOE_GIRLS_SCHOOL`), single webhook `POST /v1/niagara/power-status` with concatenated `{RealTime}{Alarm}` stream parsing, dual-key alarm correlation (`raw.niagara_alarm_events` & `silver.niagara_alarms`), grouped `GET /v1/niagara/alarms` (`open_sources`), enriched `GET /v1/schools/{school_id}/power-status` (`panels`, `data_room`, `recent_status_changes`), operator `ack` / `ack-all` APIs, live MQTT `schools/+/power/#`, and CR2 SIEM audit logging — verified live on Boys & Girls Schools.
- ✅ **Phase 7 — MoE HikCentral Pro Access Control & A.3 Event Subscription:** `hikvision_moe_access.ttl`, `POST /v1/hikvision/events/{school_id}` with `eventId` dedup & PII card masking (`****1872`), `GET /v1/hikvision/doors/status`, `smart_building.gold_hikvision_access_rollups`, live MQTT `schools/+/access/#`, built-in AK/SK HMAC-SHA256 `HikCentralClient` (`eventSubscriptionByEventTypes`), and dedicated Vendor + A.3 Subscription guides.
- ✅ **Phase 8 — MoE Navori QL SaaS Digital Signage (`D16.1`–`D16.2`) & Live Map Simulator:** Fleet-wide 60s background poller with COV diffing, expired-token auto-refresh, GPS `Address` fallback, all 8 Navori QL v2.25 APIs verified live against `saas.navori.com` (including `GetReportingDetails` & guarded `TriggerContent`), MinIO slide preview cache, LLD metadata overlay, live MQTT `signage/#`, and standalone Leaflet GPS map Digital Twin (`signage_digital_twin_simulator.html`).
- ✅ **Phase 9 — Fresh Server Productionization (Windows & Linux) & End-to-End UAT:** Full **Windows Server (`.ps1`)** and **Linux (`.sh`)** fresh deployment guides (+ PDFs), Digital Twin Quick Guides for both Cloudflare Production and LAN `192.168.1.9`, **12-test UAT Playbook** passed on both environments, and **`26/26` automated `pytest` tests passing**.

### Outstanding Roadmap (Prioritized)
1. **Priority 1 — Master Portal Integration for Smart Building Vertical:** Add `cde-building-api` (`:8095/docs`) and the `cde-smart-building-datamart` Grafana link + live `/health` probe into `portal/`.
2. **Priority 2 — Live Production Parallel Tees (Proscalar n8n + SICC Kong):** Add a non-blocking parallel HTTP Request node (`Continue On Fail: true`) in `n8n` (`proscalar_ingestion_workflow.json`) forwarding live Proscalar webhooks to `/v1/proscalar/events`, and an optional async Kong mirror / log hook forwarding live SICC VA events to `/v1/sicc/events`.
3. **Priority 3 — Phase 3B: On-Demand Multi-Discipline BMS Expansion & `dat-shift AI`:** Onboard additional BMS disciplines (HVAC chillers/AHUs, Water meters, Lighting panels) as new Brick `.ttl` models under `building/ontology/` as hardware becomes available, feeding predictive risk scoring, Spatial RAG, and 8-Part Intelligent Work Orders (`/responder` PWA).
4. **Priority 4 — Enterprise B2B Async Queue Evaluation (`RabbitMQ`):** Keep **Kong HTTPS/Webhooks** (external B2B ingress/egress), **Mosquitto MQTT over WSS** (live IoT & 3rd-party Digital Twin fan-out), and **Redis Streams** (internal hot-path) as the active core; connect as a client to external partner Kafka brokers when required (e.g., CR2 SIEM). Evaluate adding **RabbitMQ** (lightweight, ~250–400 MB RAM) in a future phase when B2B integrations require:
   * **Guaranteed delivery with retries & Dead-Letter Queues (DLQs)** for mission-critical external B2B workflows (e.g., Work Orders / Incidents to SAP, Maximo, ServiceNow, or school ERPs).
   * **Competing consumer worker queues** (process-once job distribution across multiple workers rather than MQTT broadcast fan-out).
   * **Rule-based B2B exchange routing** by school, severity, vendor, or SLA priority with built-in Management UI visibility.
   *(Only evaluate self-hosted **Kafka / Redpanda** if future multi-site scale demands 5,000+ events/sec with 7–30 day multi-consumer log replay.)*
5. **Priority 5 — Production Hardening, Retention & Operational Resilience:** See **[docs/cde-production-recommendations.md](file:///c:/Projects/cde/docs/cde-production-recommendations.md)** for the full prioritized checklist (per-vendor Kong API keys, UFW port lockdown, 10s Niagara heartbeat CR2 noise filtering, 30-day Elasticsearch ILM & Docker log rotation, persistent `vm.max_map_count`, daily DB/ACL backups, and proactive Grafana/Prometheus alerting).
