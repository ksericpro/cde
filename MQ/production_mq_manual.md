# CDE Production Message Queue (MQTT) User & Developer Manual

This manual covers how to manage **topics, roles (ACLs), and client credentials** on the production CDE Message Queue (**Eclipse Mosquitto 2 + Cedalo Management Center**), and provides ready-to-run **CLI commands** and **Python (`paho-mqtt`) client code** to publish and subscribe over the Cloudflare Tunnel (`wss://`).

---

## 1. Production Endpoints & Credentials Summary

| Service | Public URL (Cloudflare Tunnel) | Internal Docker / LAN URL | Username | Password | Role / Permissions |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Cedalo Management Center (Admin Web UI)** | **[https://isems-office-cde-celado.somesolutions.xyz/](https://isems-office-cde-celado.somesolutions.xyz/)** | `http://localhost:8089` | `admin` | `MmcUi!7bY#3cF9qH5sL2dE` | Full Web UI management of Clients, Roles, and Topic ACLs |
| **MQTT Broker — Publisher** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `mqtt://cde-mosquitto:1883`<br>*(or `ws://localhost:9002`)* | `cde-publisher` | `CdePub!4mT#8nW2xV9kJ6p` | Allowed to **Publish** to `cde/#` (`publishClientSend`) |
| **MQTT Broker — Alarms Subscriber** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `mqtt://localhost:1883`<br>*(or `ws://localhost:9002`)* | `client_alarms` | `alarmpass123` | Allowed to **Subscribe** to `cde/alarms/#` only (`role-alarms-read`) |
| **MQTT Broker — Internal Dynamic Security Admin** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `mqtt://localhost:1883` | `cedalo` | `MqAdm!9xK#2vL8pQ4zR7wN` | Used internally by Cedalo UI & `mosquitto_ctrl` CLI |

---

## 2. How MQTT Topics & Security Work in CDE

1. **Topics Are Created Automatically on Publish/Subscribe:**
   * Unlike RabbitMQ or Kafka, you do **not** need to pre-create a topic in MQTT. As soon as an authorized publisher sends a message to `cde/alarms/critical` or `cde/bacnet/telemetry`, the topic exists immediately.
   * **Wildcards:**
     * `#` (Multi-level wildcard): `cde/alarms/#` matches `cde/alarms/critical`, `cde/alarms/fire/level1`, etc.
     * `+` (Single-level wildcard): `cde/+/status` matches `cde/bacnet/status` and `cde/proscalar/status`.
2. **Deny-by-Default Zero-Trust ACLs:**
   * By default, **all** `publishClientSend` and `subscribe` actions are set to **`deny`**.
   * A client account can **only** publish or subscribe to a topic if it is assigned a **Role** that explicitly grants `allow` on that topic pattern.

---

## 3. How to Set Up a New Topic, Role & Client Account

Suppose you want to onboard a new external partner or dashboard to subscribe only to **`cde/bacnet/#`** (or publish to a specific topic):

### Method A: Via Cedalo Management Center Web UI (No Terminal Needed)

![Cedalo Management Center Web UI](./cedalo.png)

1. Open **[https://isems-office-cde-celado.somesolutions.xyz/](https://isems-office-cde-celado.somesolutions.xyz/)** and sign in with:
   * **Username:** `admin`
   * **Password:** `MmcUi!7bY#3cF9qH5sL2dE`
2. **Step 1 — Create a Role (Topic ACL):**
   * In the left sidebar, click **Roles** $\rightarrow$ **New Role**.
   * Enter **Role Name** (e.g., `role-bacnet-read`) and click **Save**.
   * Click on `role-bacnet-read` in the list $\rightarrow$ select the **ACLs** tab $\rightarrow$ click **Add Row**:
     * **ACL Type:**
       * Choose **`subscribePattern`** to allow subscribing to a topic wildcard (e.g., `cde/bacnet/#`).
       * *(Or choose **`publishClientSend`** if this role should be allowed to publish messages to that topic.)*
     * **Topic:** `cde/bacnet/#`
     * **Allow:** Toggle **ON** (`true`)
   * Click **Save**.
3. **Step 2 — Create a Client (Username & Password):**
   * In the left sidebar, click **Clients** $\rightarrow$ **New Client**:
     * **Username:** e.g., `client_bacnet`
     * **Password:** Enter a strong password
     * Click **Save**.
4. **Step 3 — Assign the Role to the Client:**
   * Click on `client_bacnet` in the Clients list.
   * Under **Roles**, select `role-bacnet-read` and click **Save**.
   * **Takes effect immediately** (zero broker downtime, persisted to `mosquitto/data/dynamic-security.json`).

---

### Method B: Via 1-Line CLI Script on `web-app-poc2`

You can also create any new subscriber client, role, and topic ACL in one command on the server using [`scripts/setup_client_alarms.sh`](./scripts/setup_client_alarms.sh):

```bash
cd /opt/cde/MQ

# Syntax: ./scripts/setup_client_alarms.sh <USERNAME> <PASSWORD> <ROLE_NAME> <TOPIC_PATTERN>
./scripts/setup_client_alarms.sh client_bacnet "BacnetSub!8kP2m" role-bacnet-read "cde/bacnet/#"
```

---

## 4. Quick CLI Testing (Publish & Subscribe)

Using the included [`scripts/test_pubsub.py`](./scripts/test_pubsub.py) script from any Windows or Linux machine over the Cloudflare Tunnel (`wss://isems-office-cde-mq.somesolutions.xyz:443`):

### Terminal 1 — Subscribe to `cde/alarms/#`
```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --tls -u client_alarms -p alarmpass123 -t "cde/alarms/#"
```

### Terminal 2 — Publish a Test Message to `cde/alarms/critical`
```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py pub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u cde-publisher -p "CdePub!4mT#8nW2xV9kJ6p" -t "cde/alarms/critical" -m "hello-from-cloudflare-tunnel"
```

![MQTT Publish & Subscribe Verification](./pub-sub.png)

---

## 5. Standalone Python Sample Clients (`paho-mqtt`)

Give the following standalone Python scripts to any external developer or partner integrating with the CDE Message Queue.

### Prerequisite
```bash
pip install paho-mqtt
```

---

### 5.1 Python Subscriber Sample (`sample_subscriber.py`)

Connects over **Cloudflare Tunnel (`wss://isems-office-cde-mq.somesolutions.xyz:443`)**, subscribes to `cde/alarms/#`, automatically parses incoming JSON messages, and reconnects if the network drops:

```python
#!/usr/bin/env python3
"""
CDE MQTT Production Subscriber Sample (WebSockets + TLS via Cloudflare Tunnel)
pip install paho-mqtt
"""
import json
import ssl
import paho.mqtt.client as mqtt

# -----------------------------------------------------------------------------
# Connection Configuration
# -----------------------------------------------------------------------------
BROKER_HOST = "isems-office-cde-mq.somesolutions.xyz"
BROKER_PORT = 443
USERNAME    = "client_alarms"
PASSWORD    = "alarmpass123"
TOPIC       = "cde/alarms/#"
KEEPALIVE   = 45  # Keep under 60s so Cloudflare Tunnel never drops idle connections


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        print(f"[Connected] Successfully connected to wss://{BROKER_HOST}:{BROKER_PORT}")
        client.subscribe(TOPIC, qos=1)
        print(f"[Subscribed] Listening on topic pattern: '{TOPIC}' ...")
    else:
        print(f"[Error] Connection failed with reason code: {reason_code}")


def on_message(client, userdata, msg):
    raw_text = msg.payload.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw_text)
        print(f"\n[ALARM RECEIVED] Topic: {msg.topic}")
        print(json.dumps(parsed, indent=2))
    except json.JSONDecodeError:
        print(f"\n[MESSAGE RECEIVED] Topic: {msg.topic} => {raw_text}")


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties=None):
    print(f"[Disconnected] Reason: {reason_code}. Auto-reconnecting...")


def main():
    # Use transport="websockets" for Cloudflare Tunnel (wss:// on port 443)
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        transport="websockets",
    )
    client.username_pw_set(USERNAME, PASSWORD)

    # Enable TLS for wss://
    client.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect

    # Automatic exponential backoff reconnect
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    print(f"Connecting to wss://{BROKER_HOST}:{BROKER_PORT} as '{USERNAME}'...")
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=KEEPALIVE)

    try:
        client.loop_forever()
    except KeyboardInterrupt:
        print("\nDisconnecting...")
        client.disconnect()


if __name__ == "__main__":
    main()
```

---

### 5.2 Python Publisher Sample (`sample_publisher.py`)

Publishes a structured JSON alarm payload to `cde/alarms/critical` over **`wss://isems-office-cde-mq.somesolutions.xyz:443`**:

```python
#!/usr/bin/env python3
"""
CDE MQTT Production Publisher Sample (WebSockets + TLS via Cloudflare Tunnel)
pip install paho-mqtt
"""
import json
import ssl
from datetime import datetime, timezone
import paho.mqtt.client as mqtt

# -----------------------------------------------------------------------------
# Connection Configuration
# -----------------------------------------------------------------------------
BROKER_HOST = "isems-office-cde-mq.somesolutions.xyz"
BROKER_PORT = 443
USERNAME    = "cde-publisher"
PASSWORD    = "CdePub!4mT#8nW2xV9kJ6p"
TOPIC       = "cde/alarms/critical"


def publish_alarm(payload_dict: dict, topic: str = TOPIC, qos: int = 1) -> None:
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        transport="websockets",
    )
    client.username_pw_set(USERNAME, PASSWORD)
    client.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    client.connect(BROKER_HOST, BROKER_PORT, keepalive=45)
    client.loop_start()

    message_json = json.dumps(payload_dict)
    info = client.publish(topic, message_json, qos=qos, retain=False)
    info.wait_for_publish(timeout=10)

    print(f"[Published] Topic='{topic}' | Mid={info.mid} | Payload={message_json}")

    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    sample_event = {
        "event_id": "ALM-2026-0001",
        "site_name": "Malaysia International Trade and Exhibition Centre",
        "source": "BACnet-P864",
        "sensor_id": "BI-1",
        "severity": "CRITICAL",
        "message": "WD3 Water Leak Detected",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    publish_alarm(sample_event)
```

---

## 6. How to Publish Directly from CDE `n8n` Workflows (Internal Docker Network)

When publishing from an **n8n workflow** (`n8n-server` on the same `cde-network` Docker network), you do not even need to go through the external Cloudflare Tunnel — connect directly over internal TCP (`:1883`):

* **n8n Node:** `MQTT`
* **Protocol:** `mqtt://`
* **Host:** `cde-mosquitto`
* **Port:** `1883`
* **Username:** `cde-publisher`
* **Password:** `CdePub!4mT#8nW2xV9kJ6p`
* **Topic:** `cde/alarms/critical` *(or dynamic expression `cde/alarms/{{ $json.severity }}`)*
