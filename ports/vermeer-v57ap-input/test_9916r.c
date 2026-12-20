// SPDX-License-Identifier: BSD-3-Clause
#include "goodix_9916r.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static struct k70_sensor sensor;
static unsigned lifted, down, moved, count;
static void receive(void *ctx,unsigned i,enum k70_phase phase,const struct k70_contact *p) {
    assert(!ctx && i<10 && p && p->x<1440 && p->y<3200);
    assert(!((lifted|down|moved)&(1u<<i)));
    if (phase==K70_LIFT) {assert(!(down|moved));lifted|=1u<<i;}
    else if (phase==K70_DOWN) down|=1u<<i;
    else {assert(phase==K70_MOVE);moved|=1u<<i;}
    count++;
}
static void clear(void) {lifted=down=moved=count=0;}
static void put(uint8_t *p,unsigned x) {p[0]=(uint8_t)x;p[1]=(uint8_t)(x>>8);}
static void checksum(uint8_t *p,unsigned len) {
    unsigned sum=0;
    for (unsigned i=0;i<len-2;i++) sum+=p[i];
    put(p+len-2,sum);
}
static unsigned packet(uint8_t *b,unsigned m) {
    unsigned n=0;
    memset(b,0,90);b[0]=0x80;
    for (int i=9;i>=0;i--) if (m&(1u<<i)) {
        uint8_t *p=b+8+(8*n++);
        p[0]=(uint8_t)((i<<4)|((i&1)<<1));
        put(p+2,14399-i);put(p+4,31999-i);put(p+6,i+5);
    }
    b[2]=(uint8_t)n;checksum(b,8);
    if (n) checksum(b+8,8*n+2);
    return n ? 10+8*n:8;
}
static void formats(void) {
    uint8_t info[1024]={0},ver[28]={0},prefix[8];
    memcpy(ver+10,"9916R",5);ver[18]=5;ver[19]=128;ver[20]=2;ver[21]=137;
    checksum(ver,28);
    assert(k70_9916_version(ver,28)==1);
    for (unsigned i=0;i<28;i++) {ver[i]^=1;assert(k70_9916_version(ver,28)<0);ver[i]^=1;}
    assert(k70_9916_version(NULL,28)<0 && k70_9916_version(ver,27)<0);
    ver[14]='S';checksum(ver,28);assert(k70_9916_version(ver,28)<0);
    assert(k70_9916_read_prefix(prefix,8,0x10070,2)==8);
    assert(!memcmp(prefix,"\xf1\x00\x01\x00\x70\xff\xff\xff",8));
    assert(k70_9916_read_prefix(prefix,7,0x10070,2)<0);
    assert(k70_9916_read_prefix(prefix,8,0x1fffff,2)<0);
    assert(k70_9916_read_prefix(prefix,8,0x10014,0)<0);
    assert(k70_9916_read_prefix(prefix,8,0x10014,1024)<0);
    const uint8_t tables[]={5,10,10,10,8};
    unsigned start[5],at=32;
    for (unsigned i=0;i<5;i++) {
        start[i]=at;info[at++]=tables[i];at+=tables[i]*2;
    }
    unsigned n=at+144;
    put(info,n);put(info+6,0x5610);put(info+8,0x653a);info[10]=0x5a;
    put(info+at+44,0x4320);put(info+at+46,1);put(info+at+48,8);put(info+at+50,8);
    for (unsigned scale=1;scale<=20;scale++) for (unsigned end=0;end<=1;end++) {
        put(info+at+138,1440*scale-end);put(info+at+140,3200*scale-end);
        checksum(info,n);
        assert(k70_9916_info(info,n,&sensor)==1 && sensor.event_address==0x14320 && sensor.units_per_pixel==scale);
    }
    for (unsigned i=0;i<n;i++) {
        assert(k70_9916_info(info,i,&sensor)<0);
        info[i]^=1;assert(k70_9916_info(info,n,&sensor)<0);info[i]^=1;
    }
    for (unsigned i=0;i<5;i++) {
        info[start[i]]++;checksum(info,n);assert(k70_9916_info(info,n,&sensor)<0);info[start[i]]--;
    }
    const unsigned bad[]={6,10,at+47,at+48,at+50,at+138,at+140};
    for (unsigned i=0;i<sizeof(bad)/sizeof(*bad);i++) {
        info[bad[i]]^=8;checksum(info,n);assert(k70_9916_info(info,n,&sensor)<0);info[bad[i]]^=8;
    }
    assert(sensor.units_per_pixel==20 && sensor.event_address==0x14320);
    put(info+at+138,14400);put(info+at+140,32000);checksum(info,n);
    assert(k70_9916_info(info,n,&sensor)==K70_OK && sensor.units_per_pixel==10);
}
int main(void) {
    formats();
    uint8_t buf[1024][90];
    unsigned len[1024];
    struct k70_contacts frames[1024]={0};
    for (unsigned a=0;a<1024;a++) {
        len[a]=packet(buf[a],a);
        assert(k70_9916_event_bytes(buf[a],8)==(int)len[a]);
        clear();
        assert(k70_9916_update(&sensor,buf[a],len[a],&frames[a],receive,NULL)==K70_OK);
        assert(down==a && !lifted && !moved && frames[a].mask==a);
        for (unsigned i=0;i<10;i++) if (a&(1u<<i)) {
            assert(frames[a].point[i].x==1439 && frames[a].point[i].y==3199 && frames[a].point[i].width==i+5);
        }
    }
    for (unsigned a=0;a<1024;a++) for (unsigned b=0;b<1024;b++) {
        struct k70_contacts state=frames[a];clear();
        assert(k70_9916_update(&sensor,buf[b],len[b],&state,receive,NULL)==K70_OK);
        assert(lifted==(a&~b) && down==(b&~a) && !moved && state.mask==b);
    }
    struct k70_contacts s=frames[3],saved=s;
    clear();
    for (unsigned n=0;n<=10;n++) {
        unsigned m=(1u<<n)-1;
        for (unsigned i=0;i<len[m];i++) {
            assert(k70_9916_update(&sensor,buf[m],i,&s,receive,NULL)==K70_BAD);
            buf[m][i]^=1;
            assert(k70_9916_update(&sensor,buf[m],len[m],&s,receive,NULL)==K70_BAD);
            buf[m][i]^=1;
        }
    }
    uint8_t p[90];
    unsigned n=packet(p,3);
    for (unsigned i=0;i<256;i++) if (i!=0x80) {
        p[0]=(uint8_t)i;checksum(p,8);
        assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)==K70_IGNORED);
    }
    packet(p,3);
    p[2]=11;checksum(p,8);assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)<0);
    unsigned bad_id[]={0,0xa0,0x11,0x13,0x1f};
    for (unsigned i=0;i<5;i++) {
        packet(p,3);p[8]=(uint8_t)bad_id[i];checksum(p+8,n-8);
        assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)<0);
    }
    packet(p,3);put(p+10,14400);checksum(p+8,n-8);
    assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)<0);
    packet(p,3);put(p+12,32000);checksum(p+8,n-8);
    assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)<0);
    assert(k70_9916_update(&sensor,NULL,n,&s,receive,NULL)<0);
    assert(k70_9916_update(&sensor,p,91,&s,receive,NULL)<0);
    assert(!memcmp(&s,&saved,sizeof(s)) && !count);
    packet(p,3);put(p+10,20);checksum(p+8,n-8);
    assert(k70_9916_update(&sensor,p,n,&s,receive,NULL)==1 && moved==2 && s.point[1].x==2);
    clear();k70_9916_release(&s,receive,NULL);k70_9916_release(&s,receive,NULL);
    assert(lifted==3 && count==2 && !s.mask);
    puts("PASS 1048576 slot transitions, 40 geometries, checksums, truncation, atomic rejection and release");
}
