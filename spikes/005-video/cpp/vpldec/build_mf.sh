#!/usr/bin/env bash
# S4.2 client, Media Foundation decoder: Windhawk's bundled LLVM 20 + mingw-w64, static link.
set -e
cd "$(dirname "$0")"
CXX="/c/Program Files/Windhawk/Compiler/bin/clang++.exe"
INC="/c/Program Files/Windhawk/Compiler/include"
LIB="/c/Program Files/Windhawk/Compiler/x86_64-w64-mingw32/lib"
VPL="C:/hermes/projects/remote-control/tools/vendor/libvpl/api"
mkdir -p bin out
"$CXX" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  -I"$VPL" -I"$INC" -L"$LIB" main_mf.cpp -o bin/mfdec.exe \
  -lmfplat -lmfuuid -lmf \
  -ld3d11 -ldxgi -ld3dcompiler_47 -ldxguid -lole32 -loleaut32 -luuid -lwinmm -lwinhttp -lws2_32 -luser32 -lgdi32 -static
echo "built bin/mfdec.exe"
