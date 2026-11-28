# 1. Production Endpoints & Credentials Summary

| Service | Public URL (Cloudflare Tunnel) | Local Target | Username | Password |
| :--- | :--- | :--- | :--- | :--- |
| **MQTT Broker (`wss://`)** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `http://localhost:9002` | • Publisher: `cde-publisher`<br>• Subscriber: `client_alarms`<br>• Broker Admin: `cedalo` | • `CdePub!4mT#8nW2xV9kJ6p`<br>• `alarmpass123`<br>• `MqAdm!9xK#2vL8pQ4zR7wN` |
| **Cedalo Management UI** | **[https://isems-office-cde-celado.somesolutions.xyz/](https://isems-office-cde-celado.somesolutions.xyz/)** | `http://localhost:8089` | `admin` | `MmcUi!7bY#3cF9qH5sL2dE` |

---

# 2. Apply New Production Passwords on `web-app-poc2` (Linux Server)

After updating `/opt/cde/MQ/.env` with the new production passwords (`MQTT_ADMIN_PASSWORD=MqAdm!9xK#2vL8pQ4zR7wN`, `MQTT_PUBLISHER_PASSWORD=CdePub!4mT#8nW2xV9kJ6p`, `MMC_ADMIN_PASSWORD=MmcUi!7bY#3cF9qH5sL2dE`):

```bash
cd /opt/cde/MQ
docker compose down
sudo rm -f mosquitto/data/dynamic-security.json management-center/config/config.json
./scripts/deploy_mq.sh
./scripts/setup_client_alarms.sh
```

---

# 2. Subscriber (Listen for Alarms)

## Linux (Local on Server)
```bash
python3 /opt/cde/MQ/scripts/test_pubsub.py sub -u client_alarms -p alarmpass123 -t "cde/alarms/#"
```

## Windows (Over Cloudflare Tunnel `wss://`)
```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --tls -u client_alarms -p alarmpass123 -t "cde/alarms/#"
```

---

# 3. Publisher (Send Alarms — Using New `MQTT_PUBLISHER_PASSWORD`)

## Linux (Local on Server)
```bash
python3 /opt/cde/MQ/scripts/test_pubsub.py pub -u cde-publisher -p 'CdePub!4mT#8nW2xV9kJ6p' -t "cde/alarms/critical" -m '{"severity":"CRITICAL","msg":"door forced open"}'
```

## Windows (Over Cloudflare Tunnel `wss://`)
```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py pub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u cde-publisher -p "CdePub!4mT#8nW2xV9kJ6p" -t "cde/alarms/critical" -m "hello-from-cloudflare-tunnel"
```
