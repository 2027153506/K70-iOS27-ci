// SPDX-License-Identifier: BSD-2-Clause-Patent
// Populate _MTLDevice's embedded _limits ivar dynamically from the real runtime's
// measured device queries using Objective-C ivar type encoding.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef bool (*k70_mtl_limit_query_fn)(void *ctx, const char *name, uint64_t *out_val);

static inline size_t k70_mtl_type_size(char tc) {
    switch (tc) {
    case 'Q': case 'q': case 'd': return 8;
    case 'I': case 'i': case 'f': return 4;
    case 'S': case 's': return 2;
    case 'B': case 'c': case 'C': return 1;
    default: return 0;
    }
}

// Parses an Objective-C struct ivar type encoding such as:
//   {?="maxFramebufferStorageBits"I..."maxTextureWidth2D"I"maxTextureHeight2D"I..."maxBufferLength"Q}
// and populates each recognized scalar integer field at its exact ABI-aligned byte offset
// inside `dst` (bounded by `dst_size`) using only values answered by `query`.
// Returns the number of fields populated, and writes the computed struct byte size to `*out_size` if non-null.
static inline unsigned k70_mtl_populate_limits_from_encoding(
    const char *encoding,
    uint8_t *dst,
    size_t dst_size,
    k70_mtl_limit_query_fn query,
    void *ctx,
    size_t *out_size)
{
    if (out_size) *out_size = 0;
    if (!encoding || !dst || !dst_size || !query) return 0;
    const char *eq = strchr(encoding, '=');
    if (!eq) return 0;

    size_t off = 0;
    size_t max_align = 1;
    unsigned populated = 0;
    const char *p = eq + 1;

    while (*p && *p != '}') {
        if (*p != '"') {
            // Unexpected anonymous field or punctuation: abort safely rather than misaligning.
            return populated;
        }
        ++p;
        const char *q = strchr(p, '"');
        if (!q) return populated;

        char fname[80];
        size_t flen = (size_t)(q - p);
        if (flen >= sizeof(fname)) flen = sizeof(fname) - 1;
        memcpy(fname, p, flen);
        fname[flen] = '\0';
        p = q + 1;

        if (*p == '[') {
            size_t cnt = 0;
            ++p;
            while (*p >= '0' && *p <= '9') {
                cnt = cnt * 10u + (size_t)(*p - '0');
                ++p;
            }
            const char tc = *p ? *p++ : '\0';
            while (*p && *p != ']') ++p;
            if (*p == ']') ++p;
            const size_t es = k70_mtl_type_size(tc);
            if (!es) return populated;
            if (es > max_align) max_align = es;
            off = (off + es - 1u) & ~(es - 1u);
            off += es * cnt;
            continue;
        }

        const char tc = *p ? *p++ : '\0';
        const size_t es = k70_mtl_type_size(tc);
        if (!es) return populated;
        if (es > max_align) max_align = es;
        off = (off + es - 1u) & ~(es - 1u);
        if (off + es > dst_size) return populated;

        if (tc == 'I' || tc == 'i' || tc == 'Q' || tc == 'q') {
            uint64_t val = 0;
            if (query(ctx, fname, &val)) {
                if (es == 4) {
                    const uint32_t v32 = val > 0xffffffffULL ? 0xffffffffu : (uint32_t)val;
                    memcpy(dst + off, &v32, 4);
                } else if (es == 8) {
                    memcpy(dst + off, &val, 8);
                }
                ++populated;
            }
        }
        off += es;
    }

    off = (off + max_align - 1u) & ~(max_align - 1u);
    if (out_size) *out_size = off;
    return populated;
}
