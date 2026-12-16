We are suppose to integrate the followng syetems to CDE:

# 1. Power monitoring (Niagara) ✅

> **Implemented & Verified Live (Local + Production Cloudflare):**
> * Internal Architecture, Deployment & Cloudflare Runbook: [`power-integrations.md`](power-integrations.md)
> * Niagara Vendor Specification: [`niagara-power-vendor-guide.md`](niagara-power-vendor-guide.md)
> * Digital Twin Integration Guide: [`digital-twin-power-integration-guide.md`](digital-twin-power-integration-guide.md)
> * Sample Digital Twin Simulator (REST Boot + Live MQ): [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html)
> * Live Test, Trigger & Reset Scripts: [`testing-and-reset-scripts.md`](testing-and-reset-scripts.md)

Thera are two aschool, namely a BOY and GIRL school. We will need to register an endpoint. This will proabably write to the datamart.

The Digital Twin (DT) will be connected to CDE to get the power status. What is the best way to give them when we receive the data? Create another cde endpoinn for DT to consume? Websocket to push to them using MQ?

## action

Create Endpoint to the receive the Vendor data (proabaly every 10s)

### boy school response

```
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
```

### girl school response

```
{
  "Girls_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}

```

# 2. Access control (HikCentral Pro) ✅

> **Implemented & Verified (`pytest` + Brick SHACL + live Docker MQ & `curl.exe`):**
> * Internal Architecture, OpenAPI V3.1.1 Reference, Deploy & Test Scripts: [`hikvision-implementation.md`](hikvision-implementation.md)
> * HikCentral Vendor Alarm Push Guide: [`hikvision-vendor-guide.md`](hikvision-vendor-guide.md)
> * Digital Twin Access Control Integration Guide: [`digital-twin-hikvision-access-guide.md`](digital-twin-hikvision-access-guide.md)
> * Unified Power & Access Digital Twin Simulator: [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html)
> * Endpoints & MQ Credentials Quick Reference: [`urls.md`](urls.md)

We are suppose to integrate HikVision Access Module.

## Response payload

'''
{
"method": "OnEventNotify",
"params": {
"sendTime": "2023-05-10T14:08:45+04:00",
"ability": "event_acs",
"events": [
{
"eventId": "C6E8DDF8B1184373989E5367F9BCD13B",
"srcIndex": "7",
"srcType": "door",
"srcName": "Door 01",
"eventType": 196893,
"status": 0,
"happenTime": "2023-05-10T14:08:11+04:00",
"data": {
"cardNo": "18446744073609551872",
"personId": "4",
"personCode": "1234567",
"checkInAndOutType": 0,
"picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
"temperatureData": "",
"temperatureStatus": 0,
"wearMaskStatus": 2,
"readerIndexCode": "1",
"readerName": "Cardreader 01"
}
}
]
},
"isHistory": 0
}
'''

# 3. Digital signage (Navori) ⚠️

The link shared is the QL player setup guide for Samsung Tizen. It covers screen installation, not the API. Could you please share:

- Navori QL API documentation (REST/SOAP)
- API URL of the Navori server (.64) and a test account/API key
- Which data you'd like on the dashboard (e.g. player online/offline, current content/playlist)
