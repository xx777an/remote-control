#!/bin/sh
set -eu
known=$1
out=$2
end=$(($(date +%s) + 360))
while [ "$(date +%s)" -lt "$end" ]; do
    date -u '+%FT%TZ'
    result=$(timeout 18 ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" -o ConnectTimeout=4 xjf 'powershell.exe -NoProfile -NonInteractive -File C:/hermes/projects/remote-control/spikes/002-unattended/Read-BootTest.ps1' 2>&1) || true
    printf '%s\n' "$result"
    case "$result" in
        *'"NewBoot":true'*'"ServiceState":"Running"'*'started service-session=0'*)
            printf '%s\n' "$result" > "$out.new"
            mv "$out.new" "$out"
            exit 0;;
    esac
    sleep 6
done
printf '%s\n' 'Timed out before observing a new boot and running probe.'
exit 1
