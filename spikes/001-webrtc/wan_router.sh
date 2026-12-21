#!/bin/sh
set -eu
file=${1:?Missing cleanup path}
chain=REMOTE_WAN_SPIKE
public=$(ip -4 -o addr show dev pppoe-wan | awk '{split($4,a,"/"); print a[1]}')
test -n "$public"
if iptables -t nat -S "$chain" >/dev/null 2>&1; then exit 1; fi
printf '%s\n' 'iptables -t nat -D prerouting_wan_rule -i pppoe-wan -j REMOTE_WAN_SPIKE 2>/dev/null || true' 'iptables -t nat -F REMOTE_WAN_SPIKE 2>/dev/null || true' 'iptables -t nat -X REMOTE_WAN_SPIKE 2>/dev/null || true' > "$file"
printf '%s\n' "iptables -t nat -D prerouting_lan_rule -i br-lan -s 192.168.6.2 -d $public -p udp --dport 49210:49217 -j DNAT --to-destination 192.168.6.2 2>/dev/null || true" 'iptables -t nat -D postrouting_lan_rule -s 192.168.6.2 -d 192.168.6.2 -p udp --dport 49210:49217 -m conntrack --ctstate DNAT -j SNAT --to-source 192.168.6.1 2>/dev/null || true' >> "$file"
printf '%s\n' 'rm -f -- "$0"' >> "$file"
(sleep 1810; test ! -f "$file" || sh "$file") </dev/null >/dev/null 2>&1 &
trap 'sh "$file"' EXIT
iptables -t nat -N "$chain"
iptables -t nat -A "$chain" -p tcp --dport 18765:18766 -j DNAT --to-destination 192.168.6.2
iptables -t nat -A "$chain" -p udp --dport 18766 -j DNAT --to-destination 192.168.6.2
iptables -t nat -A "$chain" -p udp --dport 49210:49217 -j DNAT --to-destination 192.168.6.2
iptables -t nat -I prerouting_wan_rule 1 -i pppoe-wan -j "$chain"
iptables -t nat -I prerouting_lan_rule 1 -i br-lan -s 192.168.6.2 -d "$public" -p udp --dport 49210:49217 -j DNAT --to-destination 192.168.6.2
iptables -t nat -I postrouting_lan_rule 1 -s 192.168.6.2 -d 192.168.6.2 -p udp --dport 49210:49217 -m conntrack --ctstate DNAT -j SNAT --to-source 192.168.6.1
iptables -t nat -S "$chain"
trap - EXIT
