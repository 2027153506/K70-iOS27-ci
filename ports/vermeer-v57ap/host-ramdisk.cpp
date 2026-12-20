// SPDX-License-Identifier: BSD-3-Clause
#include "SparseDisk.h"

extern "C" int check_sparse_disk(const uint8_t *input, uint64_t n, uint64_t *logical) {
    return ramPackedLayout(input,n,logical) ? 1 : 0;
}
