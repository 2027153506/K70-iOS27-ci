// SPDX-License-Identifier: MIT
// Diagnostic only. Same host as the existing reachability test. Ask the
// system resolver, without changing the resolver, network or URLSession.
#pragma once
#include <dns_sd.h>
#include <net/if.h>
typedef struct {
    double start;
    unsigned scoped,callbacks,adds,errors;
} K70DNSCheck;
static void k70DnsReply(DNSServiceRef service,DNSServiceFlags flags,uint32_t index,
        DNSServiceErrorType code,const char *name,const struct sockaddr *sa,uint32_t ttl,void *ctx) {
    (void)service;(void)name;(void)ttl;(void)index;
    K70DNSCheck *s=ctx;
    unsigned family=0;
    if(!code && sa)family=sa->sa_family==AF_INET?4:sa->sa_family==AF_INET6?6:0;
    bool add=family && (flags&kDNSServiceFlagsAdd);
    s->adds+=add;s->errors+=code!=0;
    if(++s->callbacks<=6)
        printf("FXRES response scoped=%u rc=%d family=%u add=%d ms=%u\n",
            s->scoped,(int)code,family,add,(unsigned)((now()-s->start)*1000));
}
static void k70ResolverCheck(void) {
    static dispatch_once_t once;
    dispatch_once(&once,^{
        static K70DNSCheck probes[2];
        static dispatch_queue_t work[2];
        for(unsigned i=0;i<2;++i){
            work[i]=dispatch_queue_create("org.unixnu.k70.resolve",DISPATCH_QUEUE_SERIAL);
            dispatch_async(work[i],^{
                K70DNSCheck *s=&probes[i];
                s->start=now();s->scoped=i;
                uint32_t index=i?if_nametoindex("en0"):kDNSServiceInterfaceIndexAny;
                if(i && !index){printf("FXRES scoped=1 no_interface=1\n");return;}
                DNSServiceRef op=NULL;
                printf("FXRES start scoped=%u ms=%llu\n",i,(unsigned long long)(s->start*1000));
                int e=DNSServiceGetAddrInfo(&op,0,index,kDNSServiceProtocol_IPv4|kDNSServiceProtocol_IPv6,
                                             "captive.apple.com.",k70DnsReply,s);
                int q=e || !op?-1:DNSServiceSetDispatchQueue(op,work[i]);
                printf("FXRES submitted scoped=%u rc=%d dispatch=%d ms=%u\n",i,e,q,(unsigned)((now()-s->start)*1000));
                if(e || q || !op){if(!e && op)DNSServiceRefDeallocate(op);return;}
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW,70*NSEC_PER_SEC),work[i],^{
                    DNSServiceRefDeallocate(op);
                    printf("FXRES end scoped=%u callbacks=%u adds=%u errors=%u ms=%u\n",
                        i,s->callbacks,s->adds,s->errors,(unsigned)((now()-s->start)*1000));
                });
            });
        }
    });
}
