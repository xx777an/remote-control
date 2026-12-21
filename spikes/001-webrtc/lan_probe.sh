#!/usr/bin/env bash
# LAN-only harness: phone on 192.168.6.0/24 connects to hs.xjann.cn (LAN IP 192.168.6.2).
# No router changes; firewall rules and the TURN container are scoped to one client IP.
set -euo pipefail
cd "$(dirname "$0")"
client=${LAN_CLIENT:?Missing LAN_CLIENT}
name=remote-lan-spike
network=remote-lan-spike-net
relay=172.29.248.2
export PROBE_TURN_PASSWORD=$(python -c 'import secrets; print(secrets.token_hex(24))')
server=''
network_created=0
cleanup() {
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; fi
  docker stop --timeout 2 "$name" >/dev/null 2>&1 || true
  if [ "$network_created" = 1 ]; then docker network rm "$network" >/dev/null 2>&1 || true; fi
  powershell.exe -NoProfile -NonInteractive -Command 'Get-NetFirewallRule -Name RemoteProbeLan-* -ErrorAction SilentlyContinue | Remove-NetFirewallRule' >/dev/null 2>&1 || true
  rm -f wan-links.txt
}
if docker container inspect "$name" >/dev/null 2>&1; then exit 1; fi
trap cleanup EXIT
powershell.exe -NoProfile -NonInteractive -Command "\$ErrorActionPreference='Stop'; if (Get-NetFirewallRule -Name RemoteProbeLan-* -ErrorAction SilentlyContinue) { throw 'Rule already present' }; New-NetFirewallRule -Name RemoteProbeLan-TCP -DisplayName RemoteProbeLan-TCP -Direction Inbound -Action Allow -LocalAddress 192.168.6.2 -Protocol TCP -LocalPort 18765,18766 -RemoteAddress $client | Out-Null; New-NetFirewallRule -Name RemoteProbeLan-UDP -DisplayName RemoteProbeLan-UDP -Direction Inbound -Action Allow -LocalAddress 192.168.6.2 -Protocol UDP -LocalPort 18766,49210-49217 -RemoteAddress $client | Out-Null"
docker network create --subnet 172.29.248.0/29 "$network" >/dev/null
network_created=1
docker run -d --rm --name "$name" --network "$network" --ip "$relay" -p 192.168.6.2:18766:18766/tcp -p 192.168.6.2:18766:18766/udp -p 192.168.6.2:49210-49217:49210-49217/udp coturn/coturn:4.6.3 -n --listening-ip="$relay" --relay-ip="$relay" --listening-port=18766 --external-ip="192.168.6.2/$relay" --lt-cred-mech --realm=remote-lan-spike --user="wanprobe:$PROBE_TURN_PASSWORD" --no-tls --no-dtls --no-cli --no-tcp-relay --user-quota=6 --total-quota=6 --max-bps=65536 --no-multicast-peers --min-port=49210 --max-port=49217 >/dev/null
python -u wan_signal.py &
server=$!
curl --noproxy '*' --retry 4 --retry-connrefused --max-time 4 -fsS https://hs.xjann.cn:18765/ >/dev/null
test -s wan-links.txt
WAN_PROBE_HOST=1 WAN_NATIVE_HOST=1 WAN_NATIVE_FALLBACK=1 python -u probe_edge.py
wait "$server"
