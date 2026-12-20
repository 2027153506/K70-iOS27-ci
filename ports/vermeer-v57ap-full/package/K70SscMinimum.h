// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional field in this board's sns_client_request_msg. The physical
// SUID and the sns_std_sensor_config payload are unchanged. The local
// HAL uses RATE_MINIMUM (1) and filter (true) for physical sources.
#pragma once
#include "K70SscAttribute.h"
namespace K70Ssc {
inline bool minimumRequest(uint8_t *pb,unsigned cap,unsigned &pos,const Attributes &a,
                           unsigned slot,Request op,unsigned msg,const uint8_t *body,unsigned n){
    if(!pb || !body || op!=Request::Rate || msg!=513 || slot!=4 || !a.usable() ||
       a.stream || !(a.mask&(1u<<21)) || n!=5 || body[0]!=13 || pos>cap || cap-pos<6)return false;
    // Only the two directly confirmed QMC630x rates. Do not send a
    // fallback request on a different SUID or synthesize timed samples.
    uint32_t bits=0;
    memcpy(&bits,body+1,4);
    if(bits!=a.rateBits || !((bits==0x41200000 && a.rateMilli==10000) ||
                              (bits==0x41a00000 && a.rateMilli==20000)))return false;
    constexpr uint8_t field[]={0x2a,4,8,1,16,1};
    memcpy(pb+pos,field,sizeof field);pos+=sizeof field;
    return true;
}
}
