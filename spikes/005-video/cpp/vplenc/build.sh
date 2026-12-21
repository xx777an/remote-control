#!/usr/bin/env bash
# Serial S2.3 and threaded S2.4 benchmark: Windhawk's bundled LLVM 20 + mingw-w64 (no MSVC on this box).
set -e
cd "$(dirname "$0")"
CXX="/c/Program Files/Windhawk/Compiler/bin/clang++.exe"
VPL="C:/hermes/projects/remote-control/tools/vendor/libvpl/api"
mkdir -p bin out
output=${1:-bin/vplenc.exe}
extra=()
if [[ "${RTC_TRIAL_NVENC:-0}" == 1 ]]; then
  FF="${RTC_FFMPEG_DIR:-C:/Users/Administrator/AppData/Local/hermes/cache/scratch/ffm/ffmpeg-master-latest-win64-gpl-shared}"
  extra=(-DRTC_TRIAL_NVENC -DRTC_TRIAL_NATIVE_SIZE -I"$FF/include" -L"$FF/lib" -lavcodec -lavutil)
fi
"$CXX" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  ${RTC_CAPTURE_DEFINE:+-D$RTC_CAPTURE_DEFINE} -I"$VPL" main.cpp -o "$output" \
  "${extra[@]}" -ld3d11 -ldxgi -ldxguid -ld3dcompiler -lgdi32 -lole32 -lruntimeobject -luuid -lwinmm -lws2_32 -static
echo "built $output"
