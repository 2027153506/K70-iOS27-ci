// SPDX-License-Identifier: BSD-3-Clause
// Wire layout checked against goodix_berlin_driver_9916 at d92dbc093c08.
// This decoder accepts the normal contact format. THP matrices use a different protocol.
#include "goodix_9916r.h"
#define PANEL_W 1440u
#define PANEL_H 3200u
#define MAX_SCALE (65535u / PANEL_H)
static unsigned le16(const uint8_t *b) {
    return (unsigned)b[0] | ((unsigned)b[1] << 8);
}
static uint32_t le32(const uint8_t *b) {
    return le16(b) | ((uint32_t)le16(b+2) << 16);
}
static int sum_ok(const uint8_t *b, unsigned n) {
    unsigned sum=0;
    if (n < 2) return 0;
    for (unsigned i=0; i<n-2; i++) sum+=b[i];
    return (sum & 65535u)==le16(b+n-2);
}
int k70_9916_version(const uint8_t *p, unsigned n) {
    if (!p || n!=28 || !sum_ok(p,n) || p[10]!='9' || p[11]!='9' || p[12]!='1' ||
        p[13]!='6' || p[14]!='R' || p[15]!=0 || p[16]!=0 || p[17]!=0 ||
        p[18]!=5 || p[19]!=0x80 || p[20]!=2 || p[21]!=0x89) return K70_BAD;
    return K70_OK;
}
int k70_9916_info(const uint8_t *p, unsigned n, struct k70_sensor *sensor) {
    // Fixed prefix: size, version, features and 4 one-byte matrix dimensions.
    if (!sensor || !p || n<181 || n>K70_GOODIX_INFO_MAX || le16(p)!=n ||
        !sum_ok(p,n) || le32(p+6)!=0x653a5610u || p[10]!=0x5a) return K70_BAD;
    static const uint8_t limits[]={5,10,10,10,8};
    unsigned at=32;
    for (unsigned i=0; i<sizeof(limits); ++i) {
        if (at>=n-2) return K70_BAD;
        unsigned count=p[at++];
        if (count>limits[i] || 2*count>n-2-at) return K70_BAD;
        at+=count*2;
    }
    if (n-2-at<122+20 || le16(p+at+48)!=8 || le16(p+at+50)!=8) return K70_BAD;
    uint32_t addr=le32(p+at+44);
    if (addr<0x10000 || addr>0x200000u-K70_GOODIX_PACKET_MAX) return K70_BAD;
    unsigned x=le16(p+at+122+16), y=le16(p+at+122+18);
    // Accept only integer multiples of the native panel, or paired inclusive maxima.
    if (x%PANEL_W==PANEL_W-1 && y%PANEL_H==PANEL_H-1) { ++x; ++y; }
    if (!x || !y || x%PANEL_W || y%PANEL_H || x/PANEL_W!=y/PANEL_H || y/PANEL_H>MAX_SCALE)
        return K70_BAD;
    sensor->event_address=addr;
    sensor->units_per_pixel=(uint16_t)(x/PANEL_W);
    return K70_OK;
}
int k70_9916_read_prefix(uint8_t *dest, unsigned capacity, uint32_t address, unsigned count) {
    if (!dest || capacity<K70_GOODIX_PREFIX || count==0 || count>K70_GOODIX_INFO_MAX ||
        address<0x10000u || address>0x200000u-count) return K70_BAD;
    dest[0]=0xf1;
    for (unsigned i=0;i<4;i++) dest[i+1]=(uint8_t)(address>>(24-i*8));
    dest[5]=0xff; dest[6]=0xff; dest[7]=0xff;
    return (int)K70_GOODIX_PREFIX;
}
int k70_9916_event_bytes(const uint8_t *p, unsigned n) {
    if (!p || n<8 || !sum_ok(p,8)) return K70_BAD;
    // FOD, requests, large-contact and gesture flags are never published as normal touches.
    if (p[0]!=0x80) return K70_IGNORED;
    unsigned count=p[2]&15;
    if (count>K70_CONTACTS) return K70_BAD;
    return count ? (int)(8+8*count+2) : 8;
}
void k70_9916_release(struct k70_contacts *state, k70_emit_fn emit, void *ctx) {
    if (!state || !emit) return;
    for (unsigned i=0;i<K70_CONTACTS;i++) {
        if (state->mask&(1u<<i)) emit(ctx,i,K70_LIFT,&state->point[i]);
    }
    state->mask=0;
}
int k70_9916_update(const struct k70_sensor *sensor, const uint8_t *p, unsigned n,
                   struct k70_contacts *state, k70_emit_fn emit, void *ctx) {
    if (!state || !emit || !sensor || !sensor->units_per_pixel || sensor->units_per_pixel>MAX_SCALE ||
        n>K70_GOODIX_PACKET_MAX || state->mask>=(1u<<K70_CONTACTS)) return K70_BAD;
    int needed=k70_9916_event_bytes(p,n);
    if (needed<=0) return needed;
    if (n<(unsigned)needed) return K70_BAD;
    unsigned count=p[2]&15, scale=sensor->units_per_pixel;
    if (count && !sum_ok(p+8,8*count+2)) return K70_BAD;
    // Do not change the previous set on truncation, duplicate slot, or unknown record format.
    uint16_t mask=0;
    struct k70_contact next[K70_CONTACTS];
    for (unsigned i=0;i<count;i++) {
        const uint8_t *q=p+8+8*i;
        unsigned slot=q[0]>>4, type=q[0]&15;
        unsigned x=le16(q+2),y=le16(q+4);
        if (slot>=K70_CONTACTS || (mask&(1u<<slot)) || (type!=0 && type!=2) ||
            x>=PANEL_W*scale || y>=PANEL_H*scale) return K70_BAD;
        mask|=(uint16_t)(1u<<slot);
        next[slot].x=(uint16_t)(x/scale);
        next[slot].y=(uint16_t)(y/scale);
        next[slot].width=(uint16_t)le16(q+6);
    }
    for (unsigned i=0;i<K70_CONTACTS;i++)
        if ((state->mask & ~mask)&(1u<<i)) emit(ctx,i,K70_LIFT,&state->point[i]);
    for (unsigned i=0;i<K70_CONTACTS;i++) {
        if (!(mask&(1u<<i))) continue;
        struct k70_contact *old=&state->point[i];
        if (!(state->mask&(1u<<i))) emit(ctx,i,K70_DOWN,&next[i]);
        else if (old->x!=next[i].x || old->y!=next[i].y || old->width!=next[i].width)
            emit(ctx,i,K70_MOVE,&next[i]);
        *old=next[i];
    }
    state->mask=mask;
    return K70_OK;
}
