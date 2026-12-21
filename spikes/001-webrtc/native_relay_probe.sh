#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
suffix=$(python -c 'import secrets; print(secrets.token_hex(5))')
name="remote-native-relay-$suffix"
network="$name-net"
relay=172.29.248.2
export LOCAL_TURN_PROBE=$(python -c 'import secrets; print(secrets.token_hex(24))')
container=''
bridge=''
cleanup() {
  result=$?
  trap - EXIT
  if [ -n "$container" ]; then
    docker stop --timeout 2 "$container" >/dev/null || result=1
  fi
  if [ -n "$bridge" ]; then
    docker network rm "$bridge" >/dev/null || result=1
  fi
  exit "$result"
}
trap cleanup EXIT
bridge=$(docker network create --subnet 172.29.248.0/29 "$network")
container=$(docker run -d --rm --name "$name" --network "$bridge" --ip "$relay" \
  -p 127.0.0.1:18766:18766/tcp coturn/coturn:4.6.3 \
  -n --listening-ip="$relay" --relay-ip="$relay" --listening-port=18766 \
  --lt-cred-mech --realm=native-loopback --user="probe:$LOCAL_TURN_PROBE" \
  --no-tls --no-dtls --no-cli --no-tcp-relay --user-quota=8 --total-quota=8 \
  --denied-peer-ip=0.0.0.0-255.255.255.255 --allowed-peer-ip="$relay" \
  --min-port=49400 --max-port=49415)
python -c 'import socket,time
for _ in range(30):
    try:
        with socket.create_connection(("127.0.0.1",18766),.2): break
    except OSError: time.sleep(.2)
else: raise SystemExit("Loopback TURN listener not ready")'
LOCAL_NATIVE_PROBE=1 python -u probe_edge.py
