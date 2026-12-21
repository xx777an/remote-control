#!/usr/bin/env bash
set -e
FF="C:/Users/Administrator/AppData/Local/hermes/cache/scratch/ffm/ffmpeg-master-latest-win64-gpl-shared"
CC="/c/Program Files/Windhawk/Compiler/bin/clang++.exe"
mkdir -p bin
"$CC" -target x86_64-w64-mingw32 -std=c++20 -O2 -fms-extensions -fuse-ld=lld \
  -I"$FF/include" ffdec.cpp -o bin/ffdec.exe \
  -L"$FF/lib" -lavcodec -lavutil \
  -lole32 -luuid -luser32 -lgdi32 -static
echo "built bin/ffdec.exe"
