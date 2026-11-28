# Subscriber (listen for alarms)

## linux

python3 /opt/cde/MQ/scripts/test_pubsub.py sub -u client_alarms -p alarmpass123 -t "cde/alarms/#"

## windows

cd C:\Projects\cde\MQ c
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --tls -u client_alarms -p alarmpass123 -t "cde/alarms/#"

# Publisher (send alarms)

## linux

python3 /opt/cde/MQ/scripts/test_pubsub.py pub -u cde-publisher -p cdepublisher123 -t "cde/alarms/critical" -m '{"severity":"CRITICAL","msg":"door forced open"}'

## Windows

cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py pub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u cde-publisher -p cdepublisher123 -t "cde/alarms/critical" -m "hello-from-cloudflare-tunnel"
