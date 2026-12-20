// SPDX-License-Identifier: BSD-2-Clause-Patent
// Transport for *accepted physical* sensor messages only. No periodic producer.
// HID sensor page and axis order follow IOHIDEventDriver::parse{Accel,Gyro,Compass}Element.
#pragma once
#include <stdint.h>
#include <string.h>
namespace K70Motion {
struct Payload {int32_t axis[3];};
// ReportInterval describes configured HID delivery in microseconds, not
// measured throughput. Slot 5 is emitted only alongside its source (0).
// Leave on-change streams and unconfirmed rates entirely alone.
inline uint32_t configuredInterval(unsigned slot, int32_t rateMilli) {
    if ((slot!=0 && slot!=1 && slot!=5) || rateMilli<=0) return 0;
    const auto hzMilli=static_cast<uint32_t>(rateMilli);
    if (hzMilli>1000000000u) return 0;
    return (1000000000u+hzMilli/2)/hzMilli;
}
// Signed axis angle to the horizontal, in hundredths of a degree. The
// K70 accelerometer is +Z face up, +Y upright. Never infer a heading.
// Fixed point to avoid using floating point registers in the kernel.
inline int32_t inclination(int32_t value, uint64_t perpendicularSq) {
    if (!value) return 0;
    if (!perpendicularSq) return value < 0 ? -9000 : 9000;
    uint64_t root = 0;
    const uint64_t scaled = perpendicularSq << 24;
    for (uint64_t bit = 1ull << 26; bit; bit >>= 1) {
        uint64_t test = root | bit;
        if (test * test <= scaled) root = test;
    }
    // atan(2^-i) in millionths of a degree. Each step rotates the
    // measured vector towards the horizontal component.
    const int32_t angles[] = {45000000,26565051,14036243,7125016,3576334,
        1789911,895174,447614,223811,111906,55953,27976,13988,6994,
        3497,1749,874,437};
    int64_t x = (int64_t)root, y = (value < 0 ? -(int64_t)value : value) * 4096;
    int32_t a = 0;
    for (unsigned i=0; y && i<sizeof(angles)/sizeof(*angles); i++) {
        const int sign=y>0?1:-1;
        const int64_t old=x;
        x+=sign*(y>>i);
        y-=sign*(old>>i);
        a+=sign*angles[i];
    }
    int32_t result=(a+5000)/10000;
    if(result>9000)result=9000;
    return value < 0 ? -result : result;
}

inline bool deriveTilt(const int32_t *v,unsigned count,Payload &dst) {
    if(!v || count!=3)return false;
    uint64_t sum=0,squared[3];
    for(unsigned i=0;i<3;i++){
        if(v[i]<-10820 || v[i]>10820)return false;
        squared[i]=(uint64_t)((int64_t)v[i]*v[i]);sum+=squared[i];
    }
    // Limit linear acceleration contamination. This is inclination,
    // not an inertial attitude estimate or a CoreMotion response.
    if(sum<8880ull*8880 || sum>10820ull*10820)return false;
    for(unsigned i=0;i<3;i++)dst.axis[i]=inclination(v[i],sum-squared[i]);
    return true;
}
struct Descriptor {
    uint8_t data[48];unsigned n;
    bool build(unsigned slot) {
        n=0;
        if(slot==5) {
            // Device Orientation, the 24A446 HID SensorEvent Driver matches
            // 0x20/0x8a, not 0x20/0x86. Real tilt X/Y/Z 0x047f..0x0481,
            // degrees with exponent -2. No magnetic heading or synthetic UI events.
            const uint8_t tilt[]={5,0x20,9,0x8a,0xa1,1,0x16,0xd8,0xdc,
                0x26,0x28,0x23,0x55,0x0e,0x75,32,0x95,3,0x0a,0x7f,4,
                0x0a,0x80,4,0x0a,0x81,4,0x81,2,0xc0};
            static_assert(sizeof tilt<=sizeof data,"tilt report descriptor");
            n=sizeof tilt;memcpy(data,tilt,n);return true;
        }
        if(slot==3) {
            // IOHIDEventDriver::parseProximityElement sees Consumer 0x109.
            // Linear field with exactly two values. Do not expose ADC units.
            const uint8_t nearField[]={5,0x0c,9,1,0xa1,1,0x15,0,0x25,1,
                0x75,8,0x95,1,0x0a,9,1,0x81,2,0xc0};
            static_assert(sizeof nearField<=sizeof data,"proximity report descriptor");
            n=sizeof nearField;memcpy(data,nearField,n);return true;
        }
        if(slot==2) {
            // HID sensor Ambient Light, one unsigned illuminance field in millilux.
            const uint8_t lux[]={5,0x20,9,0x41,0xa1,1,0x15,0,0x27,0xff,0xff,0xff,0x7f,
                0x55,0x0d,0x75,32,0x95,1,0x0a,0xd1,4,0x81,2,0xc0};
            n=sizeof lux;memcpy(data,lux,n);return true;
        }
        if(slot!=0 && slot!=1 && slot!=4)return false;
        unsigned top=slot==0?0x73u:slot==1?0x7au:0x8bu;
        uint8_t vendor=slot==0?0x03u:slot==1?0x09u:0x0au;
        unsigned first=slot==0?0x453u:slot==1?0x457u:0x485u;
        // Outer AppleVendor Application (0xFF00, 3/9/10) for CoreMotion PrimaryUsage matching;
        // inner Sensor Physical (0x20, 0x73/0x7a/0x8b) for HID SensorEvent Driver matching.
        const uint8_t desc[]={
            0x06,0x00,0xff,0x09,vendor,0xa1,0x01,
            0x05,0x20,0x09,(uint8_t)top,0xa1,0x00,
            0x17,0x80,0x69,0x67,0xff,0x27,0x80,0x96,0x98,0x00,0x55,0x0d,
            0x75,32,0x95,3,0x0a,(uint8_t)first,4,0x0a,(uint8_t)(first+1),4,
            0x0a,(uint8_t)(first+2),4,0x81,2,0xc0,0xc0};
        static_assert(sizeof desc<=sizeof data,"motion report size");
        n=sizeof desc;memcpy(data,desc,n);return true;
    }
};
struct Stream {
    uint32_t epoch;uint64_t ticks;
    bool encode(uint32_t gen,unsigned slot,uint64_t stamp,const int32_t *v,unsigned count,Payload &dst) {
        if(!gen || gen<epoch || !stamp || (epoch==gen && stamp<=ticks) || !v)return false;
        if(slot==5){
            if(!deriveTilt(v,count,dst))return false;
            epoch=gen;ticks=stamp;return true;
        }
        if(slot==2 || slot==3){
            if(count!=1 || v[0]<0 || (slot==3 && v[0]>1))return false;
            dst={{v[0],0,0}};epoch=gen;ticks=stamp;return true;
        }
        if(count!=3 ||
           (slot!=0 && slot!=1 && slot!=4))return false;
        Payload next={};
        for(unsigned i=0;i<3;i++){
            // SSC milli-m/s² to milli-g. Radians/s and microtesla retain the x1000 scaling.
            const int64_t x=slot==0?-(int64_t)v[i]:(int64_t)v[i];
            const int64_t y=slot==0?(x*100000+(x<0?-490332:490332))/980665:x;
            if(y>10000000 || y< -10000000)return false;
            next.axis[i]=(int32_t)y;
        }
        dst=next;epoch=gen;ticks=stamp;return true;
    }
};
}
