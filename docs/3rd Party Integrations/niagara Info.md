# Reference

- https://app.notion.com/p/MoM-Niagara-power-and-fire-integration-with-iot2-21-Dec-2026-43d0fd5260e88093a87ad74406bb5cec

- MOE_BoysSchool_JSON.docx
- MOE_GirlsSchool_JSON.docx

# Schools

- 1 x Boy
- 1 x Girl

# Devices in each school

Each school have 3 devices. Each device is a dry contact (relay) that connects to one channel of a Niagara I/O module. The devices are not sensors.

Here are the devices and their state:

## Main breaker (SCECO input)

Device: Main_SCECO_Input_L1, Main_SCECO_Input_L2, Main_SCECO_Input_L3
Normal State: Phase Available
Alarm State: Phase Loss

## UPS output

Device: UPS_Output_L1, UPS_Output_L2, UPS_Output_L3
Normal State: Phase Available
Alarm State: Phase Loss

## Fire Alarm Panel

Device: Fire_Alarm_Status
Normal State: Normal
Alarm State: In Fire

## Fire Alarm Panel

Fire_Alarm_Panel_Power_Status
Normal State: Power Available
Alarm State: Power Loss

# Data transmission

1. The Niagara station sends 1 JSON alarm record for each change of state of a point. The latency is less than 1 s.
2. Each record contains these fields: `timestamp`, `uuid`, `source Name`, `alarm Message`, `alarm Severity`, `source State`, `normal Time`, `ack State`, `ack Required`, `ack Time`.
3. One `uuid` identifies one alarm, from the alarm state to the return to normal. A new alarm has a new `uuid`.
4. At the return to normal, the station sends a second record with the same `uuid`, the state Normal and the normal time.

# Alarms and Data Format

## 1.JSON RealTime Data

### Boys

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

### Girls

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

## 2.JSON RealTime Data (Change Value to Alarm)

### Boys

{
"Boys_School": {
"System Status": {
"Main_SCECO_Input_L1": "Phase Loss",
"Main_SCECO_Input_L2": "Phase Loss",
"Main_SCECO_Input_L3": "Phase Loss",
"UPS_Output_L1": "Phase Loss",
"UPS_Output_L2": "Phase Loss",
"UPS_Output_L3": "Phase Loss",
"Fire_Alarm_Status": "In Fire",
"Fire_Alarm_Panel_Power_Status": "Power Loss"
}
}
}

### Girls

{
"Girls_School": {
"System Status": {
"Main_SCECO_Input_L1": "Phase Loss",
"Main_SCECO_Input_L2": "Phase Loss",
"Main_SCECO_Input_L3": "Phase Loss",
"UPS_Output_L1": "Phase Loss",
"UPS_Output_L2": "Phase Loss",
"UPS_Output_L3": "Phase Loss",
"Fire_Alarm_Status": "In Fire",
"Fire_Alarm_Panel_Power_Status": "Power Loss"
}
}
}

## 3.JSON Alarm Data sample :

### Sample In Case of Alarm

{
"timestamp": "2026-12-13 21:05:04.648+0300",
"uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
"source Name": "Fire_Alarm_Panel_Power_Status",
"alarm Message": "Fire Alarm Panel Power is in Loss!",
"alarm Severity": "Critical",
"source State": "Offnormal",
"normal Time": "",
"ack State": "Unacked",
"ack Required": true,
"ack Time": ""
}

### Sample In Case of back to normal

{
"timestamp": "2026-12-13 21:05:04.648+0300",
"uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
"source Name": "Fire_Alarm_Panel_Power_Status",
"alarm Message": "Fire Alarm Panel Power Back To Normal",
"alarm Severity": "Critical",
"source State": "Normal",
"normal Time": "2026-12-13 21:12:02.320+0300",
"ack State": "Unacked",
"ack Required": true,
"ack Time": ""
}

## 4.JSON RealTime & Alarm Data (Combined)

### Boys

{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:34:06.895+0300","uuid":"a8589845-b293-41fb-97b3-ed6a09b551b4","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:36:34.769+0300","ack State":"Unacked","ack Required":true,"ack Time":""}

### girls

{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:34:06.895+0300","uuid":"a8589845-b293-41fb-97b3-ed6a09b551b4","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:36:34.769+0300","ack State":"Unacked","ack Required":true,"ack Time":""}

# implementation

ON Single web hook to receive the payload

then parse the payload into two is required:

-(Real-Time State): Receives the Boys_School / Girls_School -> System Status snapshot with all 8 point values (Phase Available/Phase Loss, Normal/In Fire, Power Available/Power Loss).

- (Alarm Events): Receives the 10-field alarm record (timestamp, uuid, source Name, alarm Message, alarm Severity, source State, normal Time, ack State, ack Required, ack Time) whenever a point changes state.
