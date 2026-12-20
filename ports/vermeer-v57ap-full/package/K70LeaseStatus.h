// Local IP configuration diagnostics only. No sends, peer discovery, address
// logging, payload inspection or settings changes. Enabled for one trial.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
namespace K70Lease {
// Native IPConfiguration waits for link-layer reachability before installing
// a default IPv4 route. The direct ifnet has no IONetworkInterface input tap.
inline bool arpForStack(const uint8_t *p,size_t size,unsigned enabled){
    return enabled==1 && p && size>=42 && p[12]==8 && p[13]==6 &&
       !p[14] && p[15]==1 && p[16]==8 && !p[17] && p[18]==6 && p[19]==4 &&
       !p[20] && (p[21]==1 || p[21]==2);
}
enum Activity {Other, Probe, GatewayRequest, GatewayReply, AddressWarning, HostReply};
inline uint32_t ipv4(const uint8_t *p){
    return (uint32_t(p[0])<<24) | (uint32_t(p[1])<<16) | (uint32_t(p[2])<<8) | p[3];
}
// Accept only successful DHCP ACKs directed to this adapter. The high half
// holds the address, the low half the first router. Both stay on-device.
inline uint64_t offer(const uint8_t *b,size_t n,const uint8_t *mac){
    if(!b || !mac || n<244 || b[0]!=2 || b[1]!=1 || b[2]!=6 ||
       memcmp(b+28,mac,6) || ipv4(b+236)!=0x63825363u)return 0;
    uint32_t self=ipv4(b+16),router=0;
    bool ack=false,end=false;
    for(size_t i=240;i<n;){
        uint8_t kind=b[i++];
        if(!kind)continue;
        if(kind==255){end=true;break;}
        if(i==n)return 0;
        unsigned bytes=b[i++];
        if(bytes>n-i)return 0;
        if(kind==53){
            if(bytes!=1 || b[i]!=5 || ack)return 0;
            ack=true;
        }
        if(kind==3){
            if(bytes<4 || bytes%4 || router)return 0;
            router=ipv4(b+i);
        }
        i+=bytes;
    }
    if(!ack || !end || !self || !router || self==router)return 0;
    return uint64_t(self)<<32|router;
}
inline Activity classify(const uint8_t *p,size_t n,const uint8_t *mac,bool out,uint64_t lease){
    if(!p || !mac || !lease || n<42 || p[12]!=8 || p[13]!=6 || p[14] || p[15]!=1 ||
       p[16]!=8 || p[17] || p[18]!=6 || p[19]!=4 || p[20] || (p[21]!=1 && p[21]!=2))return Other;
    uint32_t self=uint32_t(lease>>32),gateway=uint32_t(lease);
    unsigned source=ipv4(p+28),dest=ipv4(p+38);
    bool request=p[21]==1;
    if(out && !memcmp(p+22,mac,6) && !memcmp(p+6,mac,6)){
        if(request && !source && dest==self)return Probe;
        if(request && source==self && dest==gateway)return GatewayRequest;
        if(!request && source==self && dest==gateway)return HostReply;
    }
    if(!out && memcmp(p+22,mac,6)){
        if(source==self)return AddressWarning;
        if(!request && source==gateway && dest==self && !memcmp(p+32,mac,6) &&
           !memcmp(p,mac,6) && !memcmp(p+6,p+22,6))return GatewayReply;
    }
    return Other;
}
}
