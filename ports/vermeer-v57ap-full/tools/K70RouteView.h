// Only count usable en0 IPv4 defaults. Never retain or print any addresses.
// 24A446 XNU bsd/net/route.h rt_msghdr2, bsd/net/rtsock.c rt_msg2 & ROUNDUP32.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef struct {
    uint16_t bytes;uint8_t version,type;uint16_t index,pad;
    uint32_t flags,addrs;
    uint32_t unused[19]; // fields after addrs and rt_metrics
} K70RouteHeader;
typedef struct {unsigned scoped,global;} K70Defaults;
static inline int k70ReadDefaults(const uint8_t *p,size_t n,unsigned iface,K70Defaults *out) {
    if(!p || !out || !iface || !n || sizeof(K70RouteHeader)!=92)return 0;
    K70Defaults next={0,0};
    while(n){
        K70RouteHeader h;
        if(n<sizeof h)return 0;
        memcpy(&h,p,sizeof h);
        if(h.bytes<sizeof h || h.bytes>n || h.version!=5 || h.type!=0x14 ||
           (h.bytes&3) || (h.addrs&~255u))return 0;
        // UP, GATEWAY. Exclude HOST, REJECT and BLACKHOLE.
        int good=h.index==iface && (h.flags&0x100fu)==3u && (h.addrs&7)==7;
        size_t off=sizeof h;
        for(unsigned i=0;i<8;i++)if(h.addrs&(1u<<i)){
            if(off>=h.bytes)return 0;
            const uint8_t *sa=p+off;
            unsigned len=sa[0],advance=len?((len+3)&~3u):4;
            if(advance>h.bytes-off)return 0;
            if(i<2){
                if(len<8 || sa[1]!=2)good=0;
                else if((sa[4]|sa[5]|sa[6]|sa[7])==0 ? i==1 : i==0)good=0;
            }
            if(i==2){
                for(unsigned j=4;j<len && j<8;j++)if(sa[j])good=0;
            }
            off+=advance;
        }
        if(off!=h.bytes)return 0;
        if(good){
            if(h.flags&0x1000000u)++next.scoped;
            else ++next.global;
        }
        p+=h.bytes;n-=h.bytes;
    }
    *out=next;
    return 1;
}
#ifdef __OBJC__
#include <net/if.h>
static void k70RouteState(unsigned pass) {
    unsigned index=if_nametoindex("en0");
    int mib[]={CTL_NET,PF_ROUTE,0,AF_INET,NET_RT_DUMP2,0};
    size_t size=0;int rc=-1,err=0,valid=0;
    K70Defaults status={0,0};
    if(index){
        rc=sysctl(mib,6,NULL,&size,NULL,0);err=rc?errno:0;
        if(!rc && size && size<=256*1024){
            uint8_t *bytes=calloc(size,1);
            if(bytes){
                rc=sysctl(mib,6,bytes,&size,NULL,0);err=rc?errno:0;
                if(!rc)valid=k70ReadDefaults(bytes,size,index,&status);
                free(bytes);
            }else err=ENOMEM;
        }
    }
    printf("FXROUTE step=%u ms=%llu en0=%u v4=%u valid=%d rc=%d errno=%d scoped=%u global=%u mdns=%d config=%d wifi=%d\n",
           pass,(unsigned long long)(now()*1000),index!=0,en0HasIPv4(),valid,rc,err,
           status.scoped,status.global,findProcPid("mDNSResponder"),findProcPid("configd"),findProcPid("wifid"));
}
#endif
