// Host unit test for K70MetalLimits.h against exact iOS 27.0.1 (24A446) _MTLDevice._limits encoding.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../tools/K70MetalLimits.h"

#include "../tools/K70MetalLayout.h"

static bool mock_query(void *ctx, const char *name, uint64_t *out) {
    (void)ctx;
    if (!strcmp(name, "maxColorAttachments")) { *out = 8; return true; }
    if (!strcmp(name, "maxTotalComputeThreadsPerThreadgroup")) { *out = 1024; return true; }
    if (!strcmp(name, "maxComputeThreadgroupMemory")) { *out = 32768; return true; }
    if (!strcmp(name, "minConstantBufferAlignmentBytes")) { *out = 4; return true; }
    if (!strcmp(name, "maxTextureWidth1D")) { *out = 16384; return true; }
    if (!strcmp(name, "maxTextureWidth2D")) { *out = 16384; return true; }
    if (!strcmp(name, "maxTextureHeight2D")) { *out = 16384; return true; }
    if (!strcmp(name, "maxTextureDimensionCube")) { *out = 16384; return true; }
    if (!strcmp(name, "maxTextureLayers")) { *out = 2048; return true; }
    if (!strcmp(name, "linearTextureAlignmentBytes")) { *out = 64; return true; }
    if (!strcmp(name, "iosurfaceTextureAlignmentBytes")) { *out = 64; return true; }
    if (!strcmp(name, "iosurfaceReadOnlyTextureAlignmentBytes")) { *out = 64; return true; }
    if (!strcmp(name, "maxBufferLength")) { *out = 0x40000000ULL; return true; }
    return false;
}

static uint32_t rd32(const uint8_t *b, size_t off) {
    uint32_t v = 0; memcpy(&v, b + off, 4); return v;
}
static uint64_t rd64(const uint8_t *b, size_t off) {
    uint64_t v = 0; memcpy(&v, b + off, 8); return v;
}

int main(void) {
    uint8_t buf[280];
    memset(buf, 0, sizeof(buf));
    memset(buf + 264, 0xAA, 16); // guard canary past 264-byte _limits ivar
    size_t computed = 0;
    unsigned n = k70_mtl_populate_limits_from_encoding(kIos27LimitsEncoding, buf, 264, mock_query, nullptr, &computed);
    assert(computed == 264);
    assert(n == 13);
    assert(rd32(buf, 32) == 8);           // maxColorAttachments
    assert(rd32(buf, 96) == 1024);        // maxTotalComputeThreadsPerThreadgroup
    assert(rd32(buf, 100) == 32768);      // maxComputeThreadgroupMemory
    assert(rd32(buf, 120) == 4);          // minConstantBufferAlignmentBytes
    assert(rd32(buf, 128) == 16384);      // maxTextureWidth1D
    assert(rd32(buf, 132) == 16384);      // maxTextureWidth2D (Tungsten +132!)
    assert(rd32(buf, 136) == 16384);      // maxTextureHeight2D (Tungsten +136!)
    assert(rd32(buf, 152) == 16384);      // maxTextureDimensionCube
    assert(rd32(buf, 156) == 2048);       // maxTextureLayers
    assert(rd32(buf, 160) == 64);         // linearTextureAlignmentBytes
    assert(rd32(buf, 164) == 64);         // iosurfaceTextureAlignmentBytes
    assert(rd32(buf, 168) == 64);         // iosurfaceReadOnlyTextureAlignmentBytes
    assert(rd64(buf, 256) == 0x40000000ULL); // maxBufferLength
    for (size_t i = 264; i < sizeof(buf); ++i) assert(buf[i] == 0xAA);
    printf("PASS test_k70_metal_limits: size=%zu populated=%u max2D=%ux%u maxBuf=0x%llx\n",
           computed, n, rd32(buf, 132), rd32(buf, 136), (unsigned long long)rd64(buf, 256));
    return 0;
}
