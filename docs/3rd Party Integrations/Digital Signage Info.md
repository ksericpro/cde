# server info

Server url: saas.navori.com
Login: poc.moe
Password: Pass1234

# saas api doc

https://saas.navori.com/navoriservice/apidocumentation/index.html

## Get token

curl.exe -X POST "https://saas.navori.com/navoriservice/api/GetToken" `-H "accept: application/json"` -H "Content-Type: application/json"`
-d '{\"Login\":\"poc.moe\",\"Password\":\"Pass1234\"}'

{"Status":"SUCCESS","Token":"RJUGnbPpmE/FFCOAWVnNek8ZRy6Ku8Yo"}

## Get Players

curl.exe -X GET "https://saas.navori.com/navoriservice/api/GetPlayers" `  -H "accept: application/json"`
-H "Token: RJUGnbPpmE/FFCOAWVnNek8ZRy6Ku8Yo"

## Get Playlist

curl.exe -X POST "https://saas.navori.com/navoriservice/api/GetPlaylists" `  -H "accept: application/json"`
-H "Content-Type: application/json; charset=utf-8" `  -H "Token: RJUGnbPpmE/FFCOAWVnNek8ZRy6Ku8Yo"`
-d '{\"GroupId\":12345}'

## get user profiles

curl.exe -X POST "https://saas.navori.com/navoriservice/api/GetUserProfiles" `  -H "accept: application/json"`
-H "Content-Type: application/json; charset=utf-8" `  -H "Token: RJUGnbPpmE/FFCOAWVnNek8ZRy6Ku8Yo"`
-d "{}"
