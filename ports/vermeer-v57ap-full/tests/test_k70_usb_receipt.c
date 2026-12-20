// SPDX-License-Identifier: BSD-3-Clause
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#define K70_D6_FORMAT_TEST 1
#define K70_D6_NUMBER 0x7283484920572a01ULL
#include "../k70_usb_receipt.h"
int main(void)
{
    struct k70_d6_record r = {.magic = 0x3644374bu, .version = 5, .build = K70_D6_NUMBER,
        .role = D6_Check, .count = D6_Samples, .bytes = sizeof(r)};
    assert(!k70_d6_valid(&r, D6_Check));
    r.checksum = k70_d6_integrity(&r);
    assert(k70_d6_valid(&r, D6_Check));
    assert(!k70_d6_valid(&r, D6_Native));
    for (unsigned i = 0; i < sizeof(r); i++) {
        struct k70_d6_record bad = r;
        ((unsigned char *)&bad)[i] ^= 0x40;
        assert(!k70_d6_valid(&bad, D6_Check));
    }
    r.role = D6_Native;
    r.checksum = k70_d6_integrity(&r);
    assert(k70_d6_valid(&r, D6_Native));
    r.build--;
    r.checksum = k70_d6_integrity(&r);
    assert(!k70_d6_valid(&r, D6_Native));
    r.build = K70_D6_NUMBER;
    r.role = 3;
    r.checksum = k70_d6_integrity(&r);
    assert(!k70_d6_valid(&r, 3));
    r.role = 2;
    r.count = D6_Samples - 1;
    r.checksum = k70_d6_integrity(&r);
    assert(!k70_d6_valid(&r, 2));
    puts("host format only: 752 single-byte corruptions, foreign build, bad role, truncated record refused");
}
