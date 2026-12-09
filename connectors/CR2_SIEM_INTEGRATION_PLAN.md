# CR2 SIEM Integration Plan — CDE Application & Security Log Shipping

> **Status:** Phase 1 (Python Connector, Validator & Masked Samples) **Implemented & Verified** · Phase 2 (Logstash Parallel Kafka Pipeline) **Implemented & Verified**  
> **Reference Standard:** [cr2-app-log-standard.pdf](file:///c:/Projects/cde/connectors/cr2-app-log-standard.pdf)

---

## 1. Architecture & Resilience Strategy

![CDE Centralized ELK Stack & CR2 SIEM Kafka Integration Architecture](../presentation/8.%20CDE%20ELK%20%26%20CR2%20SIEM%20Integration%20Architecture.png)

CR2 SIEM ingests a **copy** of CDE application/security logs over an encrypted **Kafka (`SASL_SSL`, `SCRAM-SHA-512`, `acks=all`)** channel (`cr2.in.cde-kafka`). CR2 never logs into CDE systems, and CDE operations must continue unaffected if CR2 is unreachable or under maintenance.

```text
                       ┌───────────────────────────────────────────────┐
                       │  CDE Subsystems (Kong, Portal/Logto, n8n,     │
                       │  Building API, Datamart ETL, Mosquitto MQ)    │
                       └───────────────────────┬───────────────────────┘
                                               │
                 ┌─────────────────────────────┴─────────────────────────────┐
                 ▼                                                           ▼
   [ Phase 1: Python CR2 Connector ]                         [ Phase 2: cde-logstash (ELK) ]
   • Schema Validator + Secret Guard                         • Pipeline 1 (main)  -> Elasticsearch (Local)
   • 25 Masked Sample Generator (.jsonl)                     • Pipeline 2 (cr2)   -> CR2 Kafka (:9093)
   • Single Test Message CLI (send_cr2_log.py)                 (Isolated queue; CR2 outage never blocks ES)
                 │                                                           │
                 └─────────────────────────────┬─────────────────────────────┘
                                               ▼
                         CR2 SIEM Kafka Broker (SASL_SSL / SCRAM-SHA-512)
                         Topic: cr2.in.cde-kafka | CA Cert: cr2-ca.pem
```

---

## 2. CR2 JSON Log Contract & CDE Component Mapping

Every event is **one single-line JSON object**, strictly `< 64 KB`, with **zero plaintext secrets** (never send passwords, bearer/basic tokens, full API keys, `whsec_` secrets, or cookies).

### Required & Optional Fields
| Field | Required | Format / Rules | Example |
| :--- | :---: | :--- | :--- |
| `time` | **Yes** | ISO-8601 timestamp **with timezone** | `2026-12-09T09:50:00+08:00` |
| `component` | **Yes** | CDE subsystem identifier | `api-gateway`, `cde-portal`, `building-api`, `datamart-etl`, `n8n-workflow`, `mq-broker` |
| `log_type` | **Yes** | Strictly one of 6 enum values | `login` \| `admin_change` \| `api_call` \| `data_access` \| `error` \| `alert_sent` |
| `user` | **Yes** | Masked username, client ID, or key ID (never full secret) | `ops.admin.01`, `client.bacnet.gw01` |
| `source_ip` | **Yes** | Caller IPv4/IPv6 (masked with RFC 5737 IPs in samples) | `203.0.113.10` |
| `action` | **Yes** | Verb/operation performed | `sign_in`, `post_power_event`, `waf_rate_limit_ban` |
| `target` | **Yes** | Resource, route, table, or asset URI | `/v1/power-events`, `smart_building.gold_sicc_va_rollups` |
| `result` | **Yes** | Strictly `success` or `failure` | `success` \| `failure` |
| `reason` | **If failed** | Short failure explanation (required when `result == "failure"`) | `invalid_hmac_signature`, `waf_burst_exceeded` |
| `message` | No | Optional concise raw/human-readable log text | `Kong WAF banned client for 60s` |

### CDE Event Mapping Across the 6 CR2 `log_type` Categories
| `log_type` | CDE Sources Mapped |
| :--- | :--- |
| **`login`** | CDE Master Portal (`cde-portal`) + Logto OIDC SSO sign-in/sign-out/failed auth; Mosquitto MQTT client auth (`mq-broker`); Kong basic-auth/key-auth failures (`api-gateway`) |
| **`admin_change`** | Logto RBAC role/user edits (`cde-portal`); Kong Admin route/plugin updates (`api-gateway`); Cedalo MQTT ACL updates (`mq-broker`); n8n workflow activation changes (`n8n-workflow`) |
| **`api_call`** | Kong Gateway proxied traffic across `/api/v1/bacnet/*`, `/api/proscalar/webhook`, `/va/sov-38alt-*`, `/v1/power-events`, `/v1/proscalar/events`, `/v1/sicc/events` |
| **`data_access`** | Gold Data Mart REST & Explorer queries (`/api/v1/datamart/*`, `/v1/datamart/*`), KG impact/root-cause queries (`/v1/kg/*`), Grafana BI queries, MinIO Parquet reads/exports |
| **`error`** | HTTP `401`/`403`/`429`/`5xx` responses, Standard Webhooks HMAC replay rejections, Kong Redis WAF 60s IP lockouts, unmapped Brick sensor quarantine events, ETL job failures |
| **`alert_sent`** | Critical alerts dispatched to iMOPS / Redis Streams / MQTT: Building `POWER_LOSS`, Optergy Water Leak / Fire Panel, Proscalar `12008` Fire / `1000` Power Fail / `4001` Tamper, SICC VA `FIRE` / `SMOKING` / `INTRUSION`, and cross-vertical KG root-cause correlations |

---

## 3. Phased Delivery Roadmap

### Phase 1 — Python Connector, Schema Validator & 25 Masked Samples (`connectors/`)
1. **Secret Hygiene:** Move `CR2_KAFKA_PASSWORD` out of `connectors/readme.md` into gitignored `connectors/.env` (with `connectors/.env.example` template).
2. **Strict Schema Validator (`cr2_siem/schema.py`):** Pydantic v2 model enforcing all required fields, timezone-aware ISO-8601 `time`, the 6 `log_type` values, mandatory `reason` on `failure`, `< 64 KB` payload cap, and an automated **secret-leak guard** blocking passwords, Bearer/Basic headers, `whsec_` secrets, cookies, and full API keys.
3. **Kafka Producer (`cr2_siem/producer.py`):** `confluent-kafka` client configured with `SASL_SSL`, `SCRAM-SHA-512`, `cr2-ca.pem`, `acks=all`, idempotence, and synchronous delivery confirmation (cross-platform Windows & Linux — no `kcat` dependency).
4. **Masked Sample Generator (`cr2_siem/samples.py`):** Produces **25 masked CDE sample JSONL lines** (`samples/cr2_masked_samples_25.jsonl`) covering all 6 `log_type`s and all CDE verticals for CR2 pre-onboarding review.
5. **CLI (`send_cr2_log.py`) & Automated Tests (`tests/test_cr2_connector.py`):**
   - Generate/validate the 25 samples (`--generate-samples`).
   - Send the single CR2 onboarding test message (`--test`) and print exact timestamp + partition/offset for CR2 confirmation.
   - Validate or stream any JSONL batch (`--validate-file`, `--send-file`, `--dry-run`).

### Phase 2 — Production Logstash Parallel Pipeline (`elk/`) *(Implemented & Verified)*
1. Mounted `connectors/cr2-ca.pem` into `cde-logstash` (`/etc/logstash/cr2-ca.pem:ro`) and wired `CR2_KAFKA_*` environment variables via `elk/.env` (`elk/.env.example`, gitignored).
2. Configured `cde-logstash` multi-pipeline (`elk/logstash/config/pipelines.yml`):
   - **`main` pipeline (`elk/logstash/pipeline/logstash.conf`):** Keeps existing Kong (`:5000`) & Filebeat (`:5044`) → Elasticsearch indexing 100% unchanged, adds direct CR2 audit TCP ingress (`:5001`), and forks a copy asynchronously to `cr2-siem` via `pipeline { send_to => [cr2_siem] }`.
   - **`cr2-siem` pipeline (`cr2_siem_filter.rb` + `cr2_siem_staging.conf` / `cr2_siem_kafka.conf`):** Transforms Kong JSON, Filebeat container logs, and direct `:5001` audit events into the exact CR2 9-field schema, redacts Bearer/Basic/JWT/`whsec_`/passwords/API keys/cookies, strips all noisy internal fields, drops healthchecks, and outputs either to local staging (`elk/logstash/cr2-staging/cr2_events.jsonl`, default) or live CR2 Kafka (`SASL_SSL`, `SCRAM-SHA-512`, `acks => "all"`, `ssl_truststore_type => "PEM"`).
3. Controlled cleanly via `CR2_SIEM_PIPELINE` in `elk/.env`:
   - Default (`cr2_siem_staging.conf`) boots cleanly before firewall whitelisting and is verifiable locally via `.\elk\scripts\test_cr2_logstash.ps1`.
   - Cutover to live shipping (`cr2_siem_kafka.conf`) requires zero config rewrites — just set `CR2_SIEM_PIPELINE=cr2_siem_kafka.conf` + `CR2_KAFKA_PASSWORD` in `elk/.env` and restart `cde-logstash`.

---

## 4. CR2 Go-Live Checklist
- [ ] **Step 1 (Firewall & Samples):** Email CR2 team your egress server IP(s) + `connectors/samples/cr2_masked_samples_25.jsonl`.
- [ ] **Step 2 (Connectivity Verification):** Once CR2 confirms firewall whitelist, run `uv run --project connectors python connectors/send_cr2_log.py --test` and send CR2 the printed timestamp for receipt confirmation.
- [ ] **Step 3 (Live Shipping):** Complete Phase 2 Logstash pipeline and flip `ENABLE_CR2_KAFKA=true`.
- [ ] **Change Control:** Notify CR2 team before changing any log schema fields.
