#pragma once
#include <windows.h>
#include <cstdint>

struct DropPoint { int x = 0, y = 0; };
static inline bool map_drop(RECT video, POINT p, int sw, int sh, DropPoint& out) {
    const int64_t w = int64_t(video.right) - video.left;
    const int64_t h = int64_t(video.bottom) - video.top;
    if (w <= 0 || h <= 0 || sw <= 0 || sh <= 0 || !PtInRect(&video, p)) return false;
    const auto x = int((int64_t(p.x) - video.left) * sw / w);
    const auto y = int((int64_t(p.y) - video.top) * sh / h);
    // The last visible pixel reaches the source edge even at a downscale.
    out = {p.x == video.right - 1 && w > 1 ? sw - 1 : x,
           p.y == video.bottom - 1 && h > 1 ? sh - 1 : y};
    return true;
}
