#!/bin/bash
set -e
C="/c/Program Files/Windhawk/Compiler"
"$C/bin/clang++.exe" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  -I"$C/include" -o bin/mfprobe3.exe mfprobe3.cpp \
  -L"$C/x86_64-w64-mingw32/lib" \
  -lmfplat -lmfuuid -lmf -ld3d11 -ldxgi -lole32 -luuid -lgdi32 -luser32 -static
echo "built bin/mfprobe3.exe"
