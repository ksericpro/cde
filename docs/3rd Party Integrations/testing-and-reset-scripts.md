# MoE Power & Access Control — Verification, Trigger & Reset Scripts

Ready-to-run PowerShell (`curl.exe`) and helper scripts for verifying and resetting **Niagara Power Monitoring** and **HikCentral Pro Access Control** on **Production Cloudflare** (`https://isems-office-cde.somesolutions.xyz`) or **Local Docker** (`http://localhost:8088`).

> **Tip:** Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome/Edge while running these scripts — it defaults to **Production Cloudflare** (`HTTPS` + `WSS :443`) and refreshes live via MQ within `< 100 ms`.
>
> *(To target Local Docker instead of Production Cloudflare in any `curl.exe` command below, replace `https://isems-office-cde.somesolutions.xyz` with `http://localhost:8088`.)*

---

## 1. One-Command Automated Demo & Reset Script

Use [`building/scripts/demo_power_and_access.ps1`](../../building/scripts/demo_power_and_access.ps1) from `C:\Projects\cde`:

```powershell
# Full animated demo against Production Cloudflare (Resets -> Faults -> Auto-Restores):
.\building\scripts\demo_power_and_access.ps1

# Full animated demo against Local Docker (:8088):
.\building\scripts\demo_power_and_access.ps1 -Local

# Reset BOTH schools (Power + Access) to GREEN / NORMAL / CLOSED only:
.\building\scripts\demo_power_and_access.ps1 -ResetOnly
.\building\scripts\demo_power_and_access.ps1 -Local -ResetOnly

# Run demo and leave CRITICAL faults active for inspection / F5 reload testing:
.\building\scripts\demo_power_and_access.ps1 -KeepFaults
```

---

## 2. Reset Both Schools to Clean Green (`NORMAL` / `CLOSED`) via `curl.exe`

```powershell
$ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
$id = Get-Date -Format "yyyyMMddHHmmssfff"

# 1. Reset BOTH Boys & Girls School Power to NORMAL / MAINS (single call)
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}},"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"

# 2. Reset Boys School Door 01 to CLOSED / NORMAL (199169)
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"RESET-BOYS-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":199169,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"

# 3. Reset Girls School Door 01 to CLOSED / NORMAL (199169)
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"RESET-GIRLS-$id","srcIndex":"101","srcType":"door","srcName":"Girls Door 01","eventType":199169,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"2","readerName":"Girls Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

## 3. Power Monitoring (Niagara) Live Triggers (`curl.exe`)

### Boys School — Healthy (`NORMAL` / `MAINS`)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Boys School — SCECO Phase L1 Failure (`WARNING` / `ON_UPS_BATTERY` Amber)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Boys School — SCECO L1 Fail + Fire Alarm (`CRITICAL` Red)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Girls School — Healthy (`NORMAL` / `MAINS`) *(Per-School Endpoint)*
```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Girls School — SCECO Phase L1 Failure (`WARNING` / `ON_UPS_BATTERY` Amber)
```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Girls School — SCECO L1 Fail + Fire Alarm (`CRITICAL` Red)
```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Boys School — Combined `{RealTime}{Alarm}`, Open Alarm Sources & Acknowledge (`D15.1` – `D15.5`)
```powershell
$base = "https://isems-office-cde.somesolutions.xyz"
$h = @{ "X-API-Key" = "cde-building-power-key-2026" }

# 1. Combined {RealTime}{Alarm} — Alarm Raised (Offnormal, FACP Power Loss)
$combinedRaised = '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}'
Invoke-RestMethod -Uri "$base/v1/niagara/power-status" -Method Post -Headers $h -ContentType "application/json" -Body $combinedRaised | ConvertTo-Json -Depth 5

# 2. Query D15.1.3 Grouped Open Alarm Sources
$al = Invoke-RestMethod -Uri "$base/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL" -Headers $h
$al.open_sources | Format-Table point_label, source_name, state, since, alarm_count, ack_state

# 3. Acknowledge single alarm (or use /v1/niagara/alarms/ack-all for bulk ack)
Invoke-RestMethod -Uri "$base/v1/niagara/alarms/c43e8914-07b4-4f3b-962c-c12680402890/ack" -Method Post -Headers $h -ContentType "application/json" -Body '{"acked_by":"dt-operator","note":"Verified panel power"}' | ConvertTo-Json -Depth 5

# 4. Combined {RealTime}{Alarm} — Back to Normal (same uuid -> CLEARED, duration_seconds: 417.67)
$combinedNormal = '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:12:02.320+0300","ack State":"Acked","ack Required":true,"ack Time":""}'
Invoke-RestMethod -Uri "$base/v1/niagara/power-status" -Method Post -Headers $h -ContentType "application/json" -Body $combinedNormal | ConvertTo-Json -Depth 5
```

### Girls School — Combined `{RealTime}{Alarm}` UPS Output Loss -> Back to Normal (`D15.3`)
```powershell
$base = "https://isems-office-cde.somesolutions.xyz"
$h = @{ "X-API-Key" = "cde-building-power-key-2026" }
$girlsUuid = "girls-ups-l1-" + (Get-Date -Format "yyyyMMddHHmmss")

# 1. Raise UPS_Output_L1 Phase Loss alarm on Girls School
$girlsRaised = '{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Loss","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-22 09:50:00.000+0300","uuid":"' + $girlsUuid + '","source Name":"UPS_Output_L1","alarm Message":"UPS Output L1 is in Phase Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}'
Invoke-RestMethod -Uri "$base/v1/niagara/power-status" -Method Post -Headers $h -ContentType "application/json" -Body $girlsRaised | ConvertTo-Json -Depth 5

# 2. Clear back to Normal with the same uuid (computes duration_seconds: 210.0)
$girlsNormal = '{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-22 09:50:00.000+0300","uuid":"' + $girlsUuid + '","source Name":"UPS_Output_L1","alarm Message":"UPS Output L1 Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-22 09:53:30.000+0300","ack State":"Unacked","ack Required":true,"ack Time":""}'
Invoke-RestMethod -Uri "$base/v1/niagara/power-status" -Method Post -Headers $h -ContentType "application/json" -Body $girlsNormal | ConvertTo-Json -Depth 5
```

### Boys School — Dynamic Custom Fields & Case-Insensitive Matching (`11` Points)
```powershell
# 1. Mixed-case core points + 3 custom extra fields (Generator, MDB Breaker, Smoke Detector) -> NORMAL
'{"Boys_School":{"System Status":{"main_sceco_input_l1":"Phase Available","Main SCECO Input L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available","Generator_Status":"Standby","MDB_Breaker_Status":"Normal","Smoke_Detector_L2":"Normal"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"

# 2. Trigger fault on custom extra field (MDB_Breaker_Status -> Tripped) -> WARNING
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available","Generator_Status":"Standby","MDB_Breaker_Status":"Tripped","Smoke_Detector_L2":"Normal"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
*(To clear leftover dynamic `%-EXT-%` test sensors on the Linux server afterwards: `docker exec cde-building-postgres psql -U cdeadmin -d cde_building -c "DELETE FROM silver.sensor_latest_status WHERE sensor_id LIKE '%-EXT-%';"`)*

*(Both `/v1/niagara/power-status` and the per-school `/v1/niagara/power-status/MOE_BOYS_SCHOOL` or `/MOE_GIRLS_SCHOOL` endpoints work identically.)*

---

## 4. Access Control (HikCentral Pro) Live Triggers (`curl.exe`)

Each block auto-generates a unique `$id` so CDE will not deduplicate repeat runs.

### Boys School (`Door 01` / `srcIndex: "7"`)

**Face Granted (`196893` → `OPEN` Cyan):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"BOYS-GRANT-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"$ts","data":{"cardNo":"18446744073609551872","personId":"4","personCode":"1234567","personType":"0","readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Access Denied (`197151` → `ACCESS_DENIED` Amber):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"BOYS-DENY-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":197151,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Force Open Alarm (`198657` → `FORCED_OPEN` Red / `CRITICAL`):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"BOYS-FORCE-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":198657,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Door Closed (`199169` → `CLOSED` Green / `NORMAL`):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"BOYS-CLOSE-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":199169,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

### Girls School (`Girls Door 01` / `srcIndex: "101"`)

**Face Granted (`196893` → `OPEN` Cyan):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"GIRLS-GRANT-$id","srcIndex":"101","srcType":"door","srcName":"Girls Door 01","eventType":196893,"status":0,"happenTime":"$ts","data":{"cardNo":"18446744073609559901","personId":"12","personCode":"7654321","personType":"0","readerIndexCode":"2","readerName":"Girls Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Force Open Alarm (`198657` → `FORCED_OPEN` Red / `CRITICAL`):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"GIRLS-FORCE-$id","srcIndex":"101","srcType":"door","srcName":"Girls Door 01","eventType":198657,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"2","readerName":"Girls Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Door Closed (`199169` → `CLOSED` Green / `NORMAL`):**
```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"GIRLS-CLOSE-$id","srcIndex":"101","srcType":"door","srcName":"Girls Door 01","eventType":199169,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"2","readerName":"Girls Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

## 5. Verification Queries (REST API & MQ Listeners)

### REST `GET` Checks (PowerShell)
```powershell
# Power snapshots (both schools, includes pre-grouped panels & recent_status_changes)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026"

# Correlated Niagara alarms + grouped open_sources (D15.1.3)
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL" -H "X-API-Key: cde-building-power-key-2026"

# Digital Signage fleet snapshot (D16.1.1)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/signage/players -H "X-API-Key: cde-building-power-key-2026"

# Access door snapshots (both schools)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/hikvision/doors/status -H "X-API-Key: cde-building-power-key-2026"

# Historical access events & Gold KPIs
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/hikvision/events?school_id=MOE_BOYS_SCHOOL&limit=10" -H "X-API-Key: cde-building-power-key-2026"
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/datamart/hikvision/MOE_BOYS_SCHOOL/summary?granularity=HOURLY" -H "X-API-Key: cde-building-power-key-2026"

# Cross-vertical Knowledge Graph impact (Main_UPS -> Fire Alarm Panel + Door 01 -> Cardreader 01)
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS/impact" -H "X-API-Key: cde-building-power-key-2026"
```

### MQ CLI Subscribers (Production Cloudflare WSS)
```powershell
cd C:\Projects\cde\MQ

# Listen to Power topics:
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"

# Listen to Access Control topics:
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/access/#"
```

---

## 6. Niagara 60s Staleness Watchdog Toggle (UAT Demo vs. Live Production)

In live production, Niagara pushes every **10 seconds**, so any school silent for **> 60 seconds** automatically flips to `OFFLINE` (`SENSOR_OFFLINE`). During manual UAT/demos (before Niagara's 10s feed is connected), pause the watchdog on the production server so manual states remain visible for 24 hours:

### Pause Watchdog for Manual UAT / Demos (Production Linux Server)
```bash
cd /opt/cde
grep -q '^NIAGARA_WATCHDOG_ENABLED=' building/.env \
  && sed -i 's/^NIAGARA_WATCHDOG_ENABLED=.*/NIAGARA_WATCHDOG_ENABLED=false/' building/.env \
  || echo 'NIAGARA_WATCHDOG_ENABLED=false' >> building/.env
grep -q '^NIAGARA_STALE_THRESHOLD_SECONDS=' building/.env \
  && sed -i 's/^NIAGARA_STALE_THRESHOLD_SECONDS=.*/NIAGARA_STALE_THRESHOLD_SECONDS=86400/' building/.env \
  || echo 'NIAGARA_STALE_THRESHOLD_SECONDS=86400' >> building/.env
docker compose -f building/docker-compose.yml up -d
```

### Re-Enable Watchdog for Live 10s Niagara Production Feed
```bash
cd /opt/cde
sed -i 's/^NIAGARA_WATCHDOG_ENABLED=.*/NIAGARA_WATCHDOG_ENABLED=true/' building/.env
sed -i 's/^NIAGARA_STALE_THRESHOLD_SECONDS=.*/NIAGARA_STALE_THRESHOLD_SECONDS=60/' building/.env
docker compose -f building/docker-compose.yml up -d
```
