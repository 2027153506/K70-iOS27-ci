/* Vermeer input geometry, derived from Android's exported multitouch axes.
 * No hardware access. This converts decoded axis values, not SPI packets. */
#include <stdint.h>
#include "geometry.h"

struct VermeerPoint {
    uint32_t x, y, slot;
};

int vermeer_native_point(int32_t raw_x, int32_t raw_y, int32_t slot,
                         struct VermeerPoint *point) {
    if (!point || (uint32_t)slot >= SLOTS ||
        (uint32_t)raw_x >= WIDTH * SCALE || (uint32_t)raw_y >= HEIGHT * SCALE)
        return 0;
    point->x = (uint32_t)raw_x / SCALE;
    point->y = (uint32_t)raw_y / SCALE;
    point->slot = (uint32_t)slot;
    return 1;
}

#ifdef K70_TEST
#include <assert.h>
#include <stdio.h>
int main(void) {
    struct VermeerPoint p;
    assert(WIDTH == 1440 && HEIGHT == 3200 && SCALE == 100 && SLOTS == 10);
    for (int i = 0; i < 144000; ++i) {
        assert(vermeer_native_point(i, 319999, 9, &p));
        assert(p.x == (unsigned)i / 100 && p.y == 3199 && p.slot == 9);
    }
    for (int i = 0; i < 320000; ++i) {
        assert(vermeer_native_point(143999, i, i % 10, &p));
        assert(p.x == 1439 && p.y == (unsigned)i / 100 && p.slot == (unsigned)i % 10);
    }
    assert(!vermeer_native_point(-1,0,0,&p));
    assert(!vermeer_native_point(0,-1,0,&p));
    assert(!vermeer_native_point(144000,0,0,&p));
    assert(!vermeer_native_point(0,320000,0,&p));
    assert(!vermeer_native_point(0,0,-1,&p));
    assert(!vermeer_native_point(0,0,10,&p));
    assert(!vermeer_native_point(0,0,0,0));
    puts("PASS 464000 single-axis samples, 10 slots, 7 invalid inputs");
    return 0;
}
#endif
