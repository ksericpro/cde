# SICC (`SOV @ 38ALT`) Sensor Cleanup — Kong Gateway Changes & Production Rollout Guide

**Reference Source:** [`docs/sicc-sensors-changes.txt`](../../docs/sicc-sensors-changes.txt)  
**Target Service:** `imops-sicc-incident-service` (Kong API Gateway `:8088` / Admin `:8001`)  
**Impact:** Zero downtime · **All 21 webhook URLs (`/va/sov-38alt-...`) remain unchanged** (no VA camera reconfiguration required).

---

## 1. Summary of Changes

After cleaning up sensor names and re-linking deleted/renamed cameras in the iMOPS database (`SOV @ 38ALT`, 21 VA sensors):
- **21 / 21 webhook paths** and **incident types** already matched Kong Gateway.
- **18 / 21 sensor payloads** already matched Kong Gateway.
- **3 Kong Lua `post-function` translator payloads** were updated so the `deviceName` and `metadata.associatedCamera` sent to iMOPS (`POST /api/incidents/monitor`) match the updated iMOPS DB exactly:

| # | Kong Route Name | Webhook Path *(Unchanged)* | Field | Previous Value | Updated Value (Matches iMOPS DB) |
| :-: | :--- | :--- | :--- | :--- | :--- |
| **8** | `va-sov-38alt-l4-icc-1-crowding` | `/va/sov-38alt-l4-icc-1-crowding` | `deviceName`<br>`associatedCamera` | `SOV 38ALT L4 ICC 1 VA CROWDING`<br>`SOV 38ALT L4 ICC 1` | **`SOV 38ALT L4 ICC 01 VA CROWDING`**<br>**`SOV 38ALT L4 ICC 01`** |
| **10** | `va-sov-38alt-l4-lift-lobby-loitering` | `/va/sov-38alt-l4-lift-lobby-loitering` | `deviceName` | `SOV 38ALT L4 LIFT LOBBY VA LOITERING` | **`SOV 38ALT L4 Lift Lobby VA LOITERING`** |
| **14** | `va-sov-38alt-main-gate-perimeter-intrusion` | `/va/sov-38alt-main-gate-perimeter-intrusion` | `deviceName` | `SOV 38ALT Main Gate Perimeter VA INTRUSION` | **`SOV 38ALT Main Gate Perimiter VA INTRUSION`** |

### Repository Files Updated
- `apigw/scripts/setup_sicc_va.sh` & `apigw/scripts/setup_sicc_va.ps1` (Kong route & Lua translator provisioning)
- `apigw/scripts/test_sicc_va.sh` & `apigw/scripts/test_sicc_va.ps1` (automated route test suite)
- `building/ontology/sicc_video_analytics.ttl` & `building/tests/test_pipeline.py` (Brick Knowledge Graph labels; `26/26` pytest passed)

---

## 2. Pre-Rollout Check (IMPORTANT — Confirm Live Upstream IP First)

Before running the setup script on production, check the **current upstream host/port** configured on `imops-sicc-incident-service` so you preserve the exact production iMOPS target:

### Linux Production Server
```bash
curl -s http://localhost:8001/services/imops-sicc-incident-service | grep -o '"host":"[^"]*","port":[0-9]*'
```

### Windows Production Server
```powershell
Invoke-RestMethod http://localhost:8001/services/imops-sicc-incident-service | Select-Object name, protocol, host, port, path
```

Note the `<IMOPS_HOST>:<IMOPS_PORT>` (for example, `10.65.51.252:13000` or `192.168.50.197:13000`).

---

## 3. Apply Changes to Production Kong Gateway

Choose **Option A** (standard git pull + idempotent setup script) or **Option B** (direct Kong Admin API patch for only the 3 routes, without touching git or other routes).

### Option A — Standard Rollout via Setup Script (Recommended)

The setup script patches existing routes and `post-function` Lua plugins **in place with zero downtime** (no container restarts needed).

#### On Linux (`/opt/cde`)
```bash
cd /opt/cde
git pull

cd /opt/cde/apigw
# Replace <IMOPS_HOST>:<IMOPS_PORT> with the exact value from Section 2
bash scripts/setup_sicc_va.sh <IMOPS_HOST>:<IMOPS_PORT>
```

#### On Windows (`C:\cde`)
```powershell
cd C:\cde
git pull

cd C:\cde\apigw
# Replace <IMOPS_HOST>:<IMOPS_PORT> with the exact value from Section 2
powershell -ExecutionPolicy Bypass -File scripts\setup_sicc_va.ps1 -UpstreamHost "<IMOPS_HOST>:<IMOPS_PORT>"
```

---

### Option B — Targeted Live Patch (Patch Only the 3 Routes via Kong Admin API)

Use this if you want to update **only the 3 changed routes** immediately on production without pulling git or touching `imops-sicc-incident-service` or the other 18 routes.

#### Linux (Bash)
```bash
SICC_AUTH_B64="Basic dml6emlvQGltb3BzLmxvY2FsOnhBSkhra203bTNWNU1odEYweEdN"

patch_route_lua() {
  local ROUTE="$1"
  local DEVICE="$2"
  local TYPE="$3"
  local WEBHOOK="$4"
  local CAMERA="$5"

  local PLUGIN_ID
  PLUGIN_ID=$(curl -s "http://localhost:8001/routes/$ROUTE/plugins" | grep -o '"id":"[^"]*","name":"post-function"' | head -n1 | cut -d'"' -f4)
  if [ -z "$PLUGIN_ID" ]; then
    echo "ERROR: post-function plugin not found on $ROUTE"
    return 1
  fi

  local LUA_CODE="local now = os.time(); kong.service.request.set_method('POST'); kong.service.request.set_header('Authorization', '$SICC_AUTH_B64'); kong.service.request.set_header('Content-Type', 'application/json'); local b = string.format('{\"site\":\"SOV @ 38ALT\",\"deviceName\":\"$DEVICE\",\"incidentType\":\"$TYPE\",\"timestamp\":%d,\"mode\":\"incident\",\"metadata\":{\"source\":\"vizzio_va\",\"webhook\":\"$WEBHOOK\",\"associatedCamera\":\"$CAMERA\"}}', now); kong.service.request.set_raw_body(b);"

  curl -s -o /dev/null -w "Patched $ROUTE -> HTTP %{http_code}\n" \
    -X PATCH "http://localhost:8001/plugins/$PLUGIN_ID" \
    --data-urlencode "config.access[]=$LUA_CODE"
}

patch_route_lua "va-sov-38alt-l4-icc-1-crowding"             "SOV 38ALT L4 ICC 01 VA CROWDING"              "CROWDING"  "crowding_sov_38alt_l4_icc_1"              "SOV 38ALT L4 ICC 01"
patch_route_lua "va-sov-38alt-l4-lift-lobby-loitering"       "SOV 38ALT L4 Lift Lobby VA LOITERING"         "LOITERING" "loitering_sov_38alt_l4_lift_lobby"        "SOV 38ALT L4 Lift Lobby"
patch_route_lua "va-sov-38alt-main-gate-perimeter-intrusion" "SOV 38ALT Main Gate Perimiter VA INTRUSION"   "INTRUSION" "intrusion_sov_38alt_main_gate_perimeter"  "SOV 38ALT Main Gate Perimeter"
```

---

## 4. Optional — Sync Smart Building Brick Ontology (`cde-building-api`)

Only required if the Smart Building Knowledge Graph (`cde-building-api` on `:8095`) is active on this server:

```bash
# Linux
cd /opt/cde
./building/scripts/deploy_building.sh --enable-mqtt
```
```powershell
# Windows
cd C:\cde
.\building\scripts\deploy_building.ps1 -EnableMqtt
```

---

## 5. Post-Rollout Verification

### Step 1 — Inspect Live Kong Lua Payloads (No Incidents Created)
Verify all 3 routes now contain the updated strings inside Kong:

#### Linux
```bash
for R in va-sov-38alt-l4-icc-1-crowding va-sov-38alt-l4-lift-lobby-loitering va-sov-38alt-main-gate-perimeter-intrusion; do
  echo "=== $R ==="
  curl -s "http://localhost:8001/routes/$R/plugins" | grep -o 'deviceName[^}]*associatedCamera[^}]*'
done
```

#### Windows (PowerShell)
```powershell
foreach ($r in @("va-sov-38alt-l4-icc-1-crowding","va-sov-38alt-l4-lift-lobby-loitering","va-sov-38alt-main-gate-perimeter-intrusion")) {
  Write-Host "=== $r ===" -ForegroundColor Cyan
  ((Invoke-RestMethod "http://localhost:8001/routes/$r/plugins").data | Where-Object name -eq "post-function").config.access
}
```

Confirm output contains:
- `SOV 38ALT L4 ICC 01 VA CROWDING` and `associatedCamera":"SOV 38ALT L4 ICC 01"`
- `SOV 38ALT L4 Lift Lobby VA LOITERING`
- `SOV 38ALT Main Gate Perimiter VA INTRUSION`

### Step 2 — Live End-to-End Trigger Test Against iMOPS
*(Note: Each command below creates a live test incident in iMOPS — notify operators or clear test incidents afterward.)*

```bash
# 1. #8 L4 ICC 01 Crowding
curl -i -X GET http://localhost:8088/va/sov-38alt-l4-icc-1-crowding \
  -u "vizzio@imops.local:xAJHkkm7m3V5MhtF0xGM"

# 2. #10 L4 Lift Lobby Loitering
curl -i -X GET http://localhost:8088/va/sov-38alt-l4-lift-lobby-loitering \
  -u "vizzio@imops.local:xAJHkkm7m3V5MhtF0xGM"

# 3. #14 Main Gate Perimeter Intrusion
curl -i -X GET http://localhost:8088/va/sov-38alt-main-gate-perimeter-intrusion \
  -u "vizzio@imops.local:xAJHkkm7m3V5MhtF0xGM"
```

Verify in the iMOPS UI / Digital Twin:
1. All 3 requests return **`HTTP/1.1 200 OK`**.
2. Each incident links to the expected sensor and camera (`SOV_38ALT_L4_ICC_01`, `SOV_38ALT_L4_LiftLobby`, `SOV_38ALT_Main_Gate_Perimeter`) on the correct floor/zone.

---

## 6. Rollback Procedure

If any sensor name needs to be reverted (for example, if `#14` in iMOPS is later renamed from `Perimiter` to `Perimeter`), re-run the targeted patch in **Section 3 (Option B)** with the previous string, or revert the commit and re-run `setup_sicc_va.sh <IMOPS_HOST>:<IMOPS_PORT>`.
