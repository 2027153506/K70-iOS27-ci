/* Host control-path tests only. No claim about acoustics or actual chip status. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "K70AwLink.h"
static uint16_t registers[2][9];
static unsigned transfers, faultAt, unmuted, writes, timeMs;
static int get(unsigned a, uint8_t reg, uint16_t *val) {
    assert(a < 2 && reg < 9);
    if (++transfers == faultAt) return 0;
    *val = registers[a][reg];
    return 1;
}
static int put(unsigned a, uint8_t reg, uint16_t val) {
    assert(a < 2 && (reg == 4 || reg == 5));
    if (++transfers == faultAt) return 0;
    if (reg == 4 && val == AW88261_SYSCTRL_ACTIVE) {
        for (unsigned i = 0; i < 2; i++) assert(registers[i][5] == 0x0900);
        unmuted++;
    }
    writes++;
    registers[a][reg] = val;
    return 1;
}
static void delay(unsigned ms) {assert(ms <= 2); timeMs += ms;}
static const K70AwBus bus = {get, put, delay};
static void start(K70AwLink *s) {
    memset(s, 0, sizeof(*s));
    memset(registers, 0, sizeof(registers));
    transfers = writes = faultAt = timeMs = unmuted = 0;
    for (unsigned a = 0; a < 2; a++) {
        registers[a][0] = 0x2113;
        registers[a][1] = 0x311;
        registers[a][4] = 0x7343;
        registers[a][5] = 0xbc0;
        for (unsigned i = 6; i < 9; i++) assert(k70_aw_format(a, i, &registers[a][i]));
        assert(registers[a][6] == (a ? 0x3808 : 0x3408));
        assert(registers[a][7] == 0x0010 && registers[a][8] == 0x0036 + a);
        assert(!(registers[a][8] & 0x40));
    }
}
static int ready(K70AwLink *s) {
    return k70_aw_identify(s, &bus) && k70_aw_start_pair(s, &bus);
}
static void off(const K70AwLink *s) {
    assert(!s->ready);
    for (unsigned a = 0; a < 2; a++)
        assert(registers[a][4] == 0x7343 && registers[a][5] == 0xbc0);
}
int main(void) {
    K70AwLink s;
    uint16_t v = 123;
    assert(!k70_aw_format(2, 6, &v) && !k70_aw_format(0, 4, &v) && v == 123);
    start(&s);
    assert(ready(&s) && s.ready == 3 && unmuted == 2);
    unsigned n = transfers;
    assert(!k70_aw_start_pair(&s, &bus) && transfers == n);
    assert(k70_aw_silence(&s, &bus));
    unsigned shutdownOps = transfers - n;
    off(&s);
    assert(k70_aw_start_pair(&s, &bus) && s.ready == 3);
    for (unsigned t = 1; t <= n; t++) {
        start(&s);
        faultAt = t;
        assert(!ready(&s) && s.failed && !s.shutdownFailure);
        off(&s);
        if (t <= 2) assert(!writes);
        assert(!k70_aw_start_pair(&s, &bus));
    }
    for (unsigned t = 1; t <= shutdownOps; t++) {
        start(&s);
        assert(ready(&s));
        faultAt = transfers + t;
        assert(!k70_aw_silence(&s, &bus) && s.shutdownFailure && !s.ready);
        assert(transfers == n + shutdownOps && !k70_aw_start_pair(&s, &bus));
    }
    for (unsigned a = 0; a < 2; a++) {
        start(&s);
        registers[a][0] = 0;
        assert(!ready(&s) && !writes);
        for (unsigned r = 4; r <= 8; r++) {
            start(&s);
            registers[a][r] ^= 1;
            assert(!ready(&s) && !unmuted);
            off(&s);
        }
        const uint16_t reject[] = {0, 1, 0x11, 0x111, 0x211, 0x310,
            0x331, 0x313, 0x315, 0x319, 0x711, 0xb11, 0x4311, 0x8311, 0xffff};
        for (unsigned i = 0; i < sizeof(reject) / sizeof(*reject); i++) {
            start(&s);
            registers[a][1] = reject[i];
            assert(!ready(&s) && !unmuted && timeMs < 90);
            off(&s);
        }
    }
    printf("Host only: %u start and %u shutdown transfer failures, 2 wrong IDs, 10 readback errors and 30 status errors rejected\n", n, shutdownOps);
}
