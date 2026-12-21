#!/usr/bin/env bash
# Restart native_stream after unexpected exit or scheduled encoder expiry.
# Normal /output switches replace only the encoder, inside native_stream.
set -u
cd /c/hermes/projects/remote-control
# Set S32_CBR_MAX_QPI=0 before launch to roll back to the stock executable.
qpi=${S32_CBR_MAX_QPI:-28}
encoder=spikes/005-video/cpp/vplenc/bin/vplenc-qpi28.exe
if [[ "$qpi" == 0 || ! -f "$encoder" ]]; then
  encoder=spikes/005-video/cpp/vplenc/bin/vplenc.exe
  qpi=0
fi
while true; do
  S32_GAME_CQP=0 S32_CBR_MAX_QPI="$qpi" python tools/native_stream.py --encoder "$encoder" \
    --host 0.0.0.0 --port 8860 --udp-port 8861 --cursor-port 8851 --cursor-default 0 \
    --output-file tmp/run/output.txt --fps 144 --kbps 12000 --seconds 3600 \
    --pointer-file tmp/run/pointer.txt --idr-file tmp/run/idr.txt \
    --log tmp/run/encoder.log
  echo "[supervisor] encoder exited, restarting in 2 s" >> tmp/run/stream.log
  sleep 2
done
