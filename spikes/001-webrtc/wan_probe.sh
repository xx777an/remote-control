#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
ssh_router=(ssh -i ~/.ssh/id_ed25519_remote -o BatchMode=yes -o ConnectTimeout=5 root@192.168.6.1)
name=remote-wan-spike
network=remote-wan-spike-net
relay=172.29.249.2
public=$("${ssh_router[@]}" "ip -4 -o addr show dev pppoe-wan" | python -c 'import ipaddress,sys; a=ipaddress.ip_address(sys.stdin.read().split()[3].split("/")[0]); assert a.is_global; print(a)')
export PROBE_TURN_PASSWORD=$(python -c 'import secrets; print(secrets.token_hex(24))')
server=''
router_armed=0
network_created=0
router_cleanup="/tmp/remote-wan-spike-$(python -c 'import secrets; print(secrets.token_hex(8))').sh"
cleanup() {
  if [ "$router_armed" = 1 ]; then "${ssh_router[@]}" "if test -f '$router_cleanup'; then sh '$router_cleanup'; fi" || true; fi
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; fi
  docker stop --timeout 2 "$name" >/dev/null 2>&1 || true
  if [ "$network_created" = 1 ]; then docker network rm "$network" >/dev/null 2>&1 || true; fi
  powershell.exe -NoProfile -Command 'Get-NetFirewallRule -Name RemoteWanSpike-* -ErrorAction SilentlyContinue | Remove-NetFirewallRule' >/dev/null 2>&1 || true
  rm -f wan-links.txt
}
if docker container inspect "$name" >/dev/null 2>&1; then exit 1; fi
trap cleanup EXIT
powershell.exe -NoProfile -NonInteractive -Command '$ErrorActionPreference="Stop"; New-NetFirewallRule -Name RemoteWanSpike-TCP -DisplayName RemoteWanSpike-TCP -Direction Inbound -Action Allow -LocalAddress 192.168.6.2 -Protocol TCP -LocalPort 18765,18766 | Out-Null; New-NetFirewallRule -Name RemoteWanSpike-UDP -DisplayName RemoteWanSpike-UDP -Direction Inbound -Action Allow -LocalAddress 192.168.6.2 -Protocol UDP -LocalPort 18766,49210-49217 | Out-Null'
docker network create --subnet 172.29.249.0/29 "$network" >/dev/null
network_created=1
docker run -d --rm --name "$name" --network "$network" --ip "$relay" -p 192.168.6.2:18766:18766/tcp -p 192.168.6.2:18766:18766/udp -p 192.168.6.2:49210-49217:49210-49217/udp coturn/coturn:4.6.3 -n --listening-ip="$relay" --relay-ip="$relay" --listening-port=18766 --external-ip="$public/$relay" --lt-cred-mech --realm=remote-wan-spike --user="wanprobe:$PROBE_TURN_PASSWORD" --no-tls --no-dtls --no-cli --no-tcp-relay --user-quota=6 --total-quota=6 --max-bps=65536 --denied-peer-ip=0.0.0.0-0.255.255.255 --denied-peer-ip=10.0.0.0-10.255.255.255 --denied-peer-ip=100.64.0.0-100.127.255.255 --denied-peer-ip=127.0.0.0-127.255.255.255 --denied-peer-ip=169.254.0.0-169.254.255.255 --denied-peer-ip=172.16.0.0-172.31.255.255 --allowed-peer-ip="$relay" --denied-peer-ip=192.168.0.0-192.168.255.255 --denied-peer-ip=224.0.0.0-255.255.255.255 --min-port=49210 --max-port=49217 >/dev/null
python -u wan_signal.py &
server=$!
curl --noproxy '*' --retry 4 --retry-connrefused --max-time 4 -fsS https://hs.xjann.cn:18765/ >/dev/null
router_armed=1
"${ssh_router[@]}" "sh -s '$router_cleanup'" < wan_router.sh
wait "$server"
