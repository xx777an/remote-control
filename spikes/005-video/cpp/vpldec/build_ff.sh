#!/usr/bin/env bash
# S4.2 client, FFmpeg + D3D11VA decoder: same toolchain and link style as build_mf.sh, plus the
# shared FFmpeg build in the scratch cache (include/ + lib/*.dll.a + bin/*.dll next to the exe).
# Only the decode stage differs from bin/mfdec.exe; build_mf.sh is untouched.
set -e
cd "$(dirname "$0")"
CXX="/c/Program Files/Windhawk/Compiler/bin/clang++.exe"
INC="/c/Program Files/Windhawk/Compiler/include"
LIB="/c/Program Files/Windhawk/Compiler/x86_64-w64-mingw32/lib"
VPL="C:/hermes/projects/remote-control/tools/vendor/libvpl/api"
FF="C:/Users/Administrator/AppData/Local/hermes/cache/scratch/ffm/ffmpeg-master-latest-win64-gpl-shared"
BIN="${RTC_VIEWER_BIN:-bin}"
SRC=main_ff.cpp
EXE=ffdec_client.exe
if [[ "${1:-}" == --window-test ]]; then
  SRC=viewer_window_fixture.cpp
  EXE=viewer_window_fixture.exe
fi
mkdir -p "$BIN"
"$CXX" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  -I"$VPL" -I"$INC" -I"$FF/include" -L"$LIB" -L"$FF/lib" "$SRC" \
  ../../../../tools/reverse_drag_ole.cpp -o "$BIN/$EXE" \
  -lavcodec -lavutil -lswscale \
  -lbcrypt -lcrypt32 -ld3d11 -ldxgi -ld3dcompiler_47 -ldxguid -lole32 -loleaut32 -luuid -lwinmm -lwinhttp -lws2_32 -limm32 -luser32 -lgdi32 -lshell32 -ldwmapi -static
cp -f "$FF"/bin/avcodec-*.dll "$FF"/bin/avutil-*.dll "$FF"/bin/avformat-*.dll "$FF"/bin/avfilter-*.dll \
      "$FF"/bin/avdevice-*.dll "$FF"/bin/swscale-*.dll "$FF"/bin/swresample-*.dll "$BIN/"
echo "built $BIN/$EXE"
