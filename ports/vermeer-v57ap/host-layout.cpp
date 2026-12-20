// SPDX-License-Identifier: BSD-3-Clause
// Host-only I/O adapter for the unmodified K70 RootLayout.h production parser.
// The only sources are three immutable memory buffers. There is no block device handle.
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <strings.h>
#include <openssl/sha.h>
static constexpr size_t kDataMax=16384;
static constexpr int kIOReturnSuccess=0;
static struct {
    const char *stage;
    uint64_t first, last;
    uint32_t magic0, magic1, manifest, windows;
} gRootDiagnostic;
static struct {
    const uint8_t *header, *entries, *manifest;
    uint64_t entriesBlock, dataBlock;
    uint32_t entryBytes, reads, violations;
} source;
static int hostRead4k(unsigned lun,uint64_t block,uint32_t count,void *out) {
    ++source.reads;
    if (lun || !count || count>4) {++source.violations;return 1;}
    unsigned n=count*4096u;
    const uint8_t *where=nullptr;
    if (block==1 && count==1) where=source.header;
    else if (block==source.entriesBlock && n==source.entryBytes) where=source.entries;
    else if (block==source.dataBlock && count==1) where=source.manifest;
    if (!where) {++source.violations;return 1;}
    memcpy(out,where,n);
    return 0;
}
const char *gRootPartitionName="unixnu";
#include "RootLayout.h"
extern "C" int k70_parse(const uint8_t *header,const uint8_t *entries,uint32_t entryBytes,
        const uint8_t *manifest,uint64_t dataBlock,uint64_t *summary,uint8_t *rows) {
    if(!header || !entries || !summary || !rows || entryBytes>kDataMax) return -3;
    source={header,entries,manifest,le64(header+72),dataBlock,entryBytes,0,0};
    gRootDiagnostic={};
    RootLayout layout={};
    const char *why=nullptr;
    bool ok=findRootLayout(&layout,&why);
    summary[0]=source.reads;summary[1]=source.violations;
    summary[2]=layout.windows;summary[3]=layout.objects;summary[4]=layout.imageBytes;
    if(!ok) return why && !strcmp(why,"no userdata partition") ? -2 : -1;
    if(layout.manifestStatus) return int(layout.manifestStatus);
    static_assert(sizeof(RootWindow)==80,"K70 root window ABI");
    memcpy(rows,layout.window,layout.windows*sizeof(RootWindow));
    memcpy(rows+layout.windows*sizeof(RootWindow),layout.object,layout.objects*sizeof(RootWindow));
    return 0;
}
