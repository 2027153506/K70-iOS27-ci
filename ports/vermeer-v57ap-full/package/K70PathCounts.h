// SPDX-License-Identifier: BSD-2-Clause-Patent
// Count UDP port 53 header directions, not requests or URL success.
// Ignore fragments, VLANs, IPv6 extension headers and non-standard ports.
// No name, address, transaction, or DNS payload is inspected or retained.
#pragma once
#include <stdint.h>
#include <stddef.h>
static inline unsigned k70DnsFamily(const uint8_t *b,size_t n,bool out) {
    if(!b || n<42)return 0;
    const uint8_t *ip=b+14;
    size_t off;
    unsigned family;
    if(b[12]==8 && b[13]==0 && ip[0]>>4==4 && ip[9]==17 && !(ip[6]&0x3f) && !ip[7]) {
        unsigned hdr=(ip[0]&15)*4;
        if(hdr<20 || ((unsigned)ip[2]<<8|ip[3])<hdr+8)return 0;
        off=hdr+14;family=4;
    }else if(b[12]==0x86 && b[13]==0xdd && ip[0]>>4==6 && ip[6]==17 && n>=62 && ((unsigned)ip[4]<<8|ip[5])>=8){
        off=54;family=6;
    }else return 0;
    if(off+8>n || ((unsigned)b[off+4]<<8|b[off+5])<8)return 0;
    off+=out?2:0;
    return b[off]==0 && b[off+1]==53?family:0;
}
