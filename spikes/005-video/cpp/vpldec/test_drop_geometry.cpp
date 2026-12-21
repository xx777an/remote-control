#include "drop_geometry.hpp"
#include <cassert>
int main() {
    DropPoint p{};
    const RECT video{0, 225, 800, 675};
    assert(!map_drop(video, {400, 224}, 1920, 1080, p));
    assert(!map_drop(video, {800, 450}, 1920, 1080, p));
    assert(!map_drop(video, {400, 675}, 1920, 1080, p));
    assert(!map_drop(video, {0, 225}, 0, 1080, p));
    assert(map_drop(video, {0, 225}, 1920, 1080, p) && p.x == 0 && p.y == 0);
    assert(map_drop(video, {400, 450}, 1920, 1080, p) && p.x == 960 && p.y == 540);
    assert(map_drop(video, {799, 674}, 1920, 1080, p) && p.x == 1919 && p.y == 1079);
    assert(map_drop({100, 80, 900, 530}, {500, 305}, 3840, 2160, p) && p.x == 1920 && p.y == 1080);
}
