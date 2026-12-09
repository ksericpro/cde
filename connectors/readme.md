# CDE Connectors — CR2 SIEM Kafka Log Shipper

Connects CDE application & security logs to **CR2 SIEM** over Kafka (`SASL_SSL`, `SCRAM-SHA-512`, `acks=all`, CA cert [`cr2-ca.pem`](file:///c:/Projects/cde/connectors/cr2-ca.pem)).

Full architecture & 2-phase rollout plan: **[CR2_SIEM_INTEGRATION_PLAN.md](file:///c:/Projects/cde/connectors/CR2_SIEM_INTEGRATION_PLAN.md)**  
Vendor specification: **[cr2-app-log-standard.pdf](file:///c:/Projects/cde/connectors/cr2-app-log-standard.pdf)**

![CDE Centralized ELK Stack & CR2 SIEM Kafka Integration Architecture](../presentation/8.%20CDE%20ELK%20%26%20CR2%20SIEM%20Integration%20Architecture.png)

---

## Connection Settings (Stored in `.env`, Gitignored)

Copy `.env.example` to `.env` and set `CR2_KAFKA_PASSWORD` (never commit plaintext credentials to git):

| Variable | Value |
| :--- | :--- |
| `CR2_KAFKA_BOOTSTRAP` | `demo-siem.solution-ai.xyz:9093` |
| `CR2_KAFKA_TOPIC` | `cr2.in.cde-kafka` |
| `CR2_KAFKA_USERNAME` | `pub.cde-kafka` |
| `CR2_KAFKA_PASSWORD` | *(stored in gitignored `connectors/.env`)* |
| `CR2_KAFKA_CA_PATH` | `cr2-ca.pem` |

demo-siem.solution-ai.xyz:9093
or 
54.255.55.41:9093
---

## Phase 1 — Python Connector, Schema Validator & 25 Masked Samples *(Implemented)*

### Directory Layout
```text
connectors/
├── CR2_SIEM_INTEGRATION_PLAN.md     # Full 2-phase integration & go-live plan
├── cr2-app-log-standard.pdf         # CR2 SIEM specification
├── cr2-ca.pem                       # CR2 Kafka TLS CA certificate
├── pyproject.toml                   # uv Python project (confluent-kafka, pydantic, python-dotenv)
├── .env.example                     # Safe env template (.env is gitignored)
├── cr2_siem/
│   ├── schema.py                    # Strict CR2 Pydantic v2 validator + <64KB + secret-leak guard
│   ├── producer.py                  # SASL_SSL / SCRAM-SHA-512 / acks=all Kafka producer
│   └── samples.py                   # 25 masked CDE sample generator (all 6 CR2 log_types)
├── samples/
│   └── cr2_masked_samples_25.jsonl  # Ready-to-send masked samples for CR2 pre-onboarding review
├── send_cr2_log.py                  # Cross-platform CLI (--generate-samples, --validate-file, --test, --send-file)
└── tests/
    └── test_cr2_connector.py        # Automated pytest suite
```

### Quickstart Commands (Windows PowerShell / Linux)

```powershell
# 1. Install dependencies (one-time)
uv sync --project c:\Projects\cde\connectors --extra dev

# 2. Run automated tests
uv run --project c:\Projects\cde\connectors pytest -v

# 3. (Re)generate & validate the 25 masked CDE samples to email to CR2 team
uv run --project c:\Projects\cde\connectors python c:\Projects\cde\connectors\send_cr2_log.py --generate-samples
uv run --project c:\Projects\cde\connectors python c:\Projects\cde\connectors\send_cr2_log.py --validate-file c:\Projects\cde\connectors\samples\cr2_masked_samples_25.jsonl

# 4. Dry-run the CR2 Section 6.2 test message (no network call)
uv run --project c:\Projects\cde\connectors python c:\Projects\cde\connectors\send_cr2_log.py --test --dry-run

# 5. Send the 1 live verification test message (once CR2 whitelists your egress IP)
uv run --project c:\Projects\cde\connectors python c:\Projects\cde\connectors\send_cr2_log.py --test
```

### Linux `kcat` Equivalent (if running from a Linux jump host)
```bash
printf '{"time":"%s","component":"test","log_type":"error","user":"test","source_ip":"203.0.113.10","action":"cr2_test","target":"cr2","result":"failure","reason":"test"}\n' "$(date -Iseconds)" \
  | kcat -P -b demo-siem.solution-ai.xyz:9093 -t cr2.in.cde-kafka \
    -X security.protocol=SASL_SSL -X sasl.mechanisms=SCRAM-SHA-512 \
    -X sasl.username=pub.cde-kafka -X sasl.password="$CR2_KAFKA_PASSWORD" \
    -X ssl.ca.location=cr2-ca.pem
```

---

## Phase 2 — Production Logstash Parallel Pipeline (`elk/`) *(Implemented)*

`cde-logstash` now runs an isolated two-pipeline architecture (`elk/logstash/config/pipelines.yml`) so local Elasticsearch indexing is **never blocked** by CR2 SIEM connectivity:
- **`main` (`elk/logstash/pipeline/logstash.conf`):** Kong (`:5000`), Direct CR2 JSON (`:5001`), and Filebeat (`:5044`) → Elasticsearch + asynchronous fork to `cr2_siem`.
- **`cr2-siem` (`cr2_siem_filter.rb` + `cr2_siem_staging.conf` / `cr2_siem_kafka.conf`):** Normalizes into CR2's exact 9-field JSON contract, redacts tokens/passwords/API keys/cookies, and ships to either local staging (default) or live CR2 Kafka.

### Staging Test (Works Offline Before Firewall Whitelist)
```powershell
# 1. Start / recreate ELK in default staging mode (CR2_SIEM_PIPELINE=cr2_siem_staging.conf)
docker compose -f c:\Projects\cde\elk\docker-compose.yml up -d --force-recreate logstash

# 2. Send synthetic Kong + Direct events and validate normalized CR2 JSONL output
.\elk\scripts\test_cr2_logstash.ps1
```

### Go-Live Cutover to CR2 Kafka (`demo-siem.solution-ai.xyz:9093`)
Once CR2 approves `samples/cr2_masked_samples_25.jsonl`, whitelists your server IP (`tcping demo-siem.solution-ai.xyz 9093` responds), and confirms receipt of `send_cr2_log.py --test`:
1. Copy `elk/.env.example` → `elk/.env`.
2. Set `CR2_SIEM_PIPELINE=cr2_siem_kafka.conf` and `CR2_KAFKA_PASSWORD=<assigned-password>` in `elk/.env`.
3. Recreate `cde-logstash`:
   ```powershell
   docker compose -f c:\Projects\cde\elk\docker-compose.yml up -d --force-recreate logstash
   ```
