// Host only. Header and length validation, never emit network packets.
#include <cassert>
#include <initializer_list>
#include <cstdio>
#include "K70LeaseStatus.h"
#include "K70NetworkNotes.h"
int main(){
    assert(!k70NetworkCategory(nullptr) && !k70NetworkCategory("connected"));
    assert(k70NetworkCategory("NO Resolver") == K70NoteNoDNS);
    assert(k70NetworkCategory("DNSConfigChanged") == K70NoteConfig);
    assert(k70NetworkCategory("disassociate after timeout") == K70NoteDisassoc);
    assert(k70NetworkCategory("unrelated message") == K70NoteNone);
    using namespace K70Lease;
    const uint8_t mac[6]={2,0,0,0,0,1};
    uint8_t dh[250]={2,1,6};
    memcpy(dh+28,mac,6);dh[16]=192;dh[18]=2;dh[19]=2;
    uint8_t opt[]={99,130,83,99,53,1,5,3,4,192,0,2,1,255};
    memcpy(dh+236,opt,sizeof opt);
    for(unsigned n=0;n<sizeof dh;n++)assert(!offer(dh,n,mac));
    uint64_t pair=offer(dh,sizeof dh,mac);assert(pair==0xc0000202c0000201ULL);
    for(unsigned i: {28u,236u,240u,241u,242u,243u,244u,249u}){
        auto old=dh[i];dh[i]=0;assert(!offer(dh,sizeof dh,mac));dh[i]=old;
    }
    uint8_t a[42]={};
    memcpy(a,mac,6);memcpy(a+32,mac,6);
    a[6]=a[22]=2;a[11]=a[27]=9;a[12]=8;a[13]=6;a[15]=1;a[16]=8;a[18]=6;a[19]=4;a[21]=2;
    memcpy(a+28,dh+245,4);memcpy(a+38,dh+16,4);
    assert(arpForStack(a,42,1) && !arpForStack(a,42,0) && !arpForStack(nullptr,42,1));
    for(unsigned len=0;len<42;len++)assert(!arpForStack(a,len,1));
    a[13]=0;assert(!arpForStack(a,42,1));a[13]=6;
    a[21]=3;assert(!arpForStack(a,42,1));a[21]=2;
    assert(classify(a,42,mac,false,pair)==GatewayReply);
    assert(classify(a,42,mac,true,pair)==Other && classify(a,42,mac,false,0)==Other);
    for(unsigned n=0;n<42;n++)assert(classify(a,n,mac,false,pair)==Other);
    a[0]=0;assert(classify(a,42,mac,false,pair)==Other);
    memcpy(a+6,mac,6);memcpy(a+22,mac,6);memcpy(a+28,dh+16,4);memcpy(a+38,dh+245,4);a[21]=1;
    assert(classify(a,42,mac,true,pair)==GatewayRequest);
    memset(a+28,0,4);memcpy(a+38,dh+16,4);
    assert(classify(a,42,mac,true,pair)==Probe);
    puts("PASS own lease and gateway checks, host only");
}
