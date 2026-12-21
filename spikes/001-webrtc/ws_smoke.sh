#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
router=(ssh -i ~/.ssh/id_ed25519_remote -o BatchMode=yes -o ConnectTimeout=5 root@192.168.6.1)
rollback="/tmp/remote-wss-$(python -c 'import secrets; print(secrets.token_hex(8))').sh"
server=''
armed=0
cleanup() {
  if [ "$armed" = 1 ]; then "${router[@]}" "test ! -f '$rollback' || sh '$rollback'" || true; fi
  if [ -n "$server" ]; then kill "$server" 2>/dev/null || true; fi
  powershell.exe -NoProfile -Command 'Get-NetFirewallRule -Name RemoteWssSmoke -ErrorAction SilentlyContinue | Remove-NetFirewallRule' >/dev/null 2>&1 || true
}
trap cleanup EXIT
powershell.exe -NoProfile -NonInteractive -Command '$ErrorActionPreference="Stop"; New-NetFirewallRule -Name RemoteWssSmoke -DisplayName RemoteWssSmoke -Direction Inbound -Action Allow -LocalAddress 192.168.6.2 -Protocol TCP -LocalPort 18765 | Out-Null'
python -u ws_smoke.py &
server=$!
curl --noproxy '*' --retry 4 --retry-connrefused --max-time 4 -fsS --resolve hs.xjann.cn:18765:192.168.6.2 https://hs.xjann.cn:18765/ws-smoke >/dev/null
armed=1
"${router[@]}" "sh -s '$rollback'" <<'ROUTER'
set -eu
file=$1
umask 077
printf '%s\n' 'iptables -t nat -D prerouting_wan_rule -i pppoe-wan -p tcp --dport 18765 -m comment --comment remote-wss-smoke -j DNAT --to-destination 192.168.6.2 2>/dev/null || true' 'rm -f -- "$0"' > "$file"
(sleep 610; test ! -f "$file" || sh "$file") </dev/null >/dev/null 2>&1 &
iptables -t nat -I prerouting_wan_rule 1 -i pppoe-wan -p tcp --dport 18765 -m comment --comment remote-wss-smoke -j DNAT --to-destination 192.168.6.2
iptables -t nat -C prerouting_wan_rule -i pppoe-wan -p tcp --dport 18765 -m comment --comment remote-wss-smoke -j DNAT --to-destination 192.168.6.2
ROUTER
printf 'WAN_RULE_READY\n'
wait "$server"
