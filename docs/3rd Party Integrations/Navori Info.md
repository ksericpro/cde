# server info

Server url: saas.navori.com
Login: poc.moe
Password: Pass1234

# saas api doc

https://saas.navori.com/navoriservice/apidocumentation/index.html
MOE-Navori-API-Summary-EN.html

# Digital Twin

Navori-map.jpeg

Based on the **MOE Navori QL API Usage Summary** and the **Navori Live Map** screenshot, your digital twin should focus on **asset location, device health/alerts, current playback status, and basic test-player control**—not live video streaming or full CMS scheduling.

Here is what to display on the digital twin, organized by UI layer:

### 1. Spatial Map / 3D Scene (Pins & Clustering)

From the Live Map reference and `GetPlayers` / `GetGroups`, plot each signage screen as a physical pin or 3D asset on the school map:

- **Pinned asset marker:** Name, Player ID, GPS coordinates (lat/long), and Group name (e.g., `Group 135243`).
- **Unmapped bucket:** Keep a small counter or drawer for players without coordinates (like the `16 TOTAL / 7 MAPPED / 9 NO PIN` breakdown in the screenshot) so operators know nothing is missing from inventory.
- **Status color:** Color-code pins by online/active status and alert count (e.g., green = active & 0 alerts, red/amber = active alerts or stale last contact time).

### 2. Node Detail Panel (When Clicking a Screen)

When an operator selects a pin on the digital twin, show a compact card backed by `GetPlayers`, `GetPlayersById`, and `GetReportingDetails`:

- **Identity & Connectivity:** Player name, ID, group name, active/inactive state, and **last contact time**.
- **Alerts:** Alert count and device alert details (note that alert acknowledgements happen only in the twin, since sending acknowledgements back to Navori is out of scope).
- **Current Playlist:** Name of the playlist currently assigned/playing.
- **Today's Playback History:** A simple timeline/table of the player's playback log for the current day in Riyadh (`GetReportingDetails`).

### 3. Control Action (Scoped to Test Player Only)

For the designated test player and approved test playlists (checked via `GetPlaylists` and `GetPlaylistsById`), expose two buttons backed by `TriggerContent`:

- **Trigger Once (`Once`):** Play the selected test playlist once.
- **Release (`Release`):** Release the active trigger.
- **Verification cue:** Clearly label the API response as _"Command accepted"_ rather than _"Playing"_—actual playback verification has to come from the player reports (`GetReportingDetails`).

### What to Leave Out

To stay aligned with the current integration scope, **do not** build UI slots for:

- Live screen viewing / live video preview
- Two-way alert acknowledgement synced back to Navori
- Automated playlist scheduling or media publishing

# Implementation

Based on this, can u see how CDE can help integrate and push to Digital Twin

# ApI

## Get token

curl.exe -X POST "https://saas.navori.com/navoriservice/api/GetToken" `-H "accept: application/json"` -H "Content-Type: application/json"`
-d '{\"Login\":\"poc.moe\",\"Password\":\"Pass1234\"}'

{"Status":"SUCCESS","Token":"RJUGnbPpmE/FFCOAWVnNek8ZRy6Ku8Yo"}

## Get Players

$token = (Invoke-RestMethod -Uri "https://saas.navori.com/navoriservice/api/GetToken" -Method Post -ContentType "application/json" -Body '{"Login":"poc.moe","Password":"Pass1234"}').Token

curl.exe -X POST "https://saas.navori.com/navoriservice/api/GetPlayers" `  -H "accept: application/json"`
-H "Content-Type: application/json; charset=utf-8" `  -H "Token: $token"`
-d '{\"Filter\":\"\"}'

{"Status":"SUCCESS","PlayerList":[{"Active":true,"GroupId":150333,"Id":135265,"Name":"Player6","SerialNumber":"B838A - 38334 - 3896F - 9618D - FA510 - 7A98F - 609D2","TriggerAddon":false,"GroupName":"POC","LastNotify":"0001-01-01T00:00:00","AlertCount":0,"Plan":"Professional"}]}

## Get Playlist

#### Fetch playlists in Group 150333 (POC)

$playlists = Invoke-RestMethod -Uri "https://saas.navori.com/navoriservice/api/GetPlaylists" `    -Method Post`
-Headers $headers `    -ContentType "application/json; charset=utf-8"`
-Body (@{ GroupId = 150333 } | ConvertTo-Json)

$playlists.PlaylistList | ConvertTo-Json -Depth 5

[
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278381,
"Mute": true,
"Name": "MOE TEST - BAI - Welcome"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278397,
"Mute": true,
"Name": "MOE TEST - BAI-DS01 - Good morning"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278398,
"Mute": true,
"Name": "MOE TEST - BAI-DS02 - Book club"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278399,
"Mute": true,
"Name": "MOE TEST - BAI-DS03 - Space lab"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278400,
"Mute": true,
"Name": "MOE TEST - BAI-DS04 - Match day"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278401,
"Mute": true,
"Name": "MOE TEST - BAI-DS05 - Art studio"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278402,
"Mute": true,
"Name": "MOE TEST - BAI-DS06 - Chess club"
},
{
"GroupId": 150333,
"Color": "#229C92",
"PriorityOption": "Schedule",
"Id": 278382,
"Mute": true,
"Name": "MOE TEST - FBK - Welcome"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278403,
"Mute": true,
"Name": "MOE TEST - FBK-DS01 - Science fair"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278404,
"Mute": true,
"Name": "MOE TEST - FBK-DS02 - Garden club"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278405,
"Mute": true,
"Name": "MOE TEST - FBK-DS03 - Math lab"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278406,
"Mute": true,
"Name": "MOE TEST - FBK-DS04 - Poetry hour"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278407,
"Mute": true,
"Name": "MOE TEST - FBK-DS05 - Photo walk"
},
{
"GroupId": 150333,
"Color": "#3966A5",
"PriorityOption": "Schedule",
"Id": 278408,
"Mute": true,
"Name": "MOE TEST - FBK-DS06 - Code club"
}
]
