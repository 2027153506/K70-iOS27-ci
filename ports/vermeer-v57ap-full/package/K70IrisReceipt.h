// SPDX-License-Identifier: BSD-2-Clause-Patent
// A single threaded interrupt may drain both HFI responses. Only a fresh,
// successful INIT plus the version reply permits use of the live power vote.
#pragma once
#include <stdint.h>
namespace K70Iris {
constexpr int Init=1,Version=2,Clocked=4,Drained=8,Result=16,Healthy=32;
constexpr int All=Init|Version|Clocked|Drained|Result|Healthy;
inline bool version(const char (&str)[128]){
    unsigned i=0;
    for(;i<3 && str[i]>='0' && str[i]<='9';++i){}
    if(i && str[i++]!=':')return false;
    constexpr char prefix[]="video-firmware.";
    for(unsigned j=0;j<sizeof(prefix)-1;j++)if(str[i++]!=prefix[j])return false;
    if(str[i]<'0' || str[i]>'9')return false;
    for(;i<128;i++)if(!str[i])return true;
    return false;
}
struct Protocol {
    bool started=false,init=false,answered=false,ok=false;
    void begin(bool cold){started=cold;init=answered=ok=false;}
    void response(bool signalled){if(started && signalled)init=true;}
    void finish(bool complete){answered=true;ok=started && init && complete;}
    int flags(bool haveVersion,bool powered,bool recovering,int top,int bottom,bool pending,bool clean)const{
        return ((started && init)?Init:0) | ((started && haveVersion)?Version:0) |
           (powered?Clocked:0) | ((top>0 && top==bottom && !pending)?Drained:0) |
           ((answered && ok)?Result:0) | ((!recovering && clean)?Healthy:0);
    }
};
// The high bit denotes an in-progress update. Read the generation twice,
// without taking v.lock or sleeping under the camera clock lock.
inline void publish(volatile int32_t (&p)[24],int flags,int irq,int processed,int pending){
    uint32_t sequence=uint32_t(__atomic_load_n(&p[23],__ATOMIC_RELAXED))&0x7fffffff;
    sequence=sequence==0x7fffffff?1:sequence+1;
    __atomic_store_n(&p[23],int32_t(sequence|0x80000000u),__ATOMIC_SEQ_CST);
    __atomic_store_n(&p[18],flags,__ATOMIC_RELAXED);
    __atomic_store_n(&p[19],irq,__ATOMIC_RELAXED);
    __atomic_store_n(&p[20],processed,__ATOMIC_RELAXED);
    __atomic_store_n(&p[21],pending,__ATOMIC_RELAXED);
    __atomic_store_n(&p[22],p[5],__ATOMIC_RELAXED);
    __atomic_store_n(&p[23],int32_t(sequence),__ATOMIC_RELEASE);
}
inline bool current(volatile int32_t (&p)[24],int irq){
    const int seq=__atomic_load_n(&p[23],__ATOMIC_ACQUIRE);
    if(seq<=0 || irq<=0 || __atomic_load_n(&p[18],__ATOMIC_RELAXED)!=All ||
       __atomic_load_n(&p[19],__ATOMIC_RELAXED)!=irq || __atomic_load_n(&p[20],__ATOMIC_RELAXED)!=irq ||
       __atomic_load_n(&p[21],__ATOMIC_RELAXED) || __atomic_load_n(&p[22],__ATOMIC_RELAXED)!=2 ||
       p[3]!=irq || p[4]!=irq || p[5]!=2 || p[6] || p[7] || p[8] || p[9] || p[15] || p[17])return false;
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    return __atomic_load_n(&p[23],__ATOMIC_ACQUIRE)==seq;
}
}
