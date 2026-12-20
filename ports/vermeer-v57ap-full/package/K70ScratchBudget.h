// SPDX-License-Identifier: BSD-2-Clause-Patent
// Used only by the isolated seed. Never change the wired-memory limit or
// discard a sector in order to keep a test running.
#pragma once
#define K70_SCRATCH_HARD_BYTES (768ull << 20)
#define K70_SCRATCH_SOFT_BYTES (448ull << 20)
static inline int k70_scratch_stop(unsigned long long committed, unsigned failed) {
    return failed ? 2 : committed >= K70_SCRATCH_SOFT_BYTES ? 1 : 0;
}
