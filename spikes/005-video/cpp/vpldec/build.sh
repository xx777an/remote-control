#!/usr/bin/env bash
# S4.2 client: Windhawk's bundled LLVM 20 + mingw-w64, static link (same toolchain as vplenc).
set -e
cd "$(dirname "$0")"
CXX="/c/Program Files/Windhawk/Compiler/bin/clang++.exe"
VPL="C:/hermes/projects/remote-control/tools/vendor/libvpl/api"
mkdir -p bin out
"$CXX" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  -I"$VPL" main.cpp -o bin/vpldec.exe \
  -ld3d11 -ldxgi -ld3dcompiler_47 -ldxguid -lole32 -luuid -lwinmm -lwinhttp -luser32 -lgdi32 -static
echo "built bin/vpldec.exe"
