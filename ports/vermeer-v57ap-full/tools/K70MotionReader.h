// SPDX-License-Identifier: MIT
// No user-client opens. Observe the standard event driver's published
// report age for our own products, through ordinary registry permissions.
// Age tracks handler entry. It cannot establish app delivery or correctness.
#pragma once
#include <mach/mach_time.h>
extern mach_port_t IOServiceGetMatchingService(mach_port_t,CFDictionaryRef CF_RELEASES_ARGUMENT);
extern CFTypeRef IORegistryEntryCreateCFProperty(mach_port_t,CFStringRef,CFAllocatorRef,uint32_t) CF_RETURNS_RETAINED;
extern kern_return_t IOObjectRelease(mach_port_t);
static void k70ObserveMotion(void) {
    NSArray *names=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",
                     @"K70 TCS3720 Illuminance",@"K70 TCS3720 Proximity",@"K70 QMC630x Magnetic Field",
                     @"K70 LSM6DSV Inclination"];
    NSArray *keys=@[@"Accel",@"Gyro",@"AmbientLightSensor",@"",@"Compass",@"DeviceOrientation"];
    unsigned found=0;
    for(unsigned pass=0;pass<100;pass++) @autoreleasepool {
        for(unsigned i=0;i<names.count;i++) {
            if(pass%5==0){
                // IOHIDInterface::serializeDebugState reports DriverKit queue activity,
                // independently of properties published on the event driver.
                NSDictionary *key=@{@"IOProviderClass":@"IOHIDInterface",
                    @"IOPropertyMatch":@{@"Product":names[i],@"Transport":@"SSC"}};
                mach_port_t iface=IOServiceGetMatchingService(MACH_PORT_NULL,(__bridge_retained CFDictionaryRef)key);
                if(iface){
                    id stats=CFBridgingRelease(IORegistryEntryCreateCFProperty(iface,CFSTR("DebugState"),NULL,0));
                    IOObjectRelease(iface);
                    NSArray *keys2=@[@"ReportAvailableCalls",@"ReportAvailableRuns",@"CreatedBuffers",@"ReleasedBuffers"];
                    long long x[4]={-1,-1,-1,-1};
                    if([stats isKindOfClass:NSDictionary.class])for(int j=0;j<4;j++){
                        id n=[(NSDictionary *)stats objectForKey:keys2[j]];
                        if([n isKindOfClass:NSNumber.class])x[j]=[n longLongValue];
                    }
                    printf("FXMOTION_QUEUE slot=%u pass=%u calls=%lld runs=%lld created=%lld released=%lld mono_ms=%llu\n",
                        i,pass,x[0],x[1],x[2],x[3],(unsigned long long)(now()*1000));
                }else printf("FXMOTION_QUEUE slot=%u pass=%u iface=0\n",i,pass);
            }
            NSDictionary *match=@{@"IOProviderClass":@"IOHIDEventDriver",
                @"IOPropertyMatch":@{@"Product":names[i],@"Transport":@"SSC"}};
            mach_port_t entry=IOServiceGetMatchingService(MACH_PORT_NULL,(__bridge_retained CFDictionaryRef)match);
            if(!entry){
                if(pass%10==0 || (found&(1u<<i)))printf("FXMOTION_DRIVER slot=%u seen=0 pass=%u\n",i,pass);
                found&=~(1u<<i);continue;
            }
            int supported=-1;
            // This driver publishes no dedicated proximity property. Leave
            // support unknown instead of treating a missing key as a negative.
            if(i!=3 && (!(found&(1u<<i)) || pass%10==0)) {
                id key=CFBridgingRelease(IORegistryEntryCreateCFProperty(entry,(__bridge CFStringRef)keys[i],NULL,0));
                supported=[key isKindOfClass:NSDictionary.class] && [(NSDictionary *)key count]>0;
            }
            found|=1u<<i;
            id debug=CFBridgingRelease(IORegistryEntryCreateCFProperty(entry,CFSTR("DebugState"),NULL,0));
            uint64_t host=mach_continuous_time();
            IOObjectRelease(entry);
            NSNumber *age=[debug isKindOfClass:NSDictionary.class]?[(NSDictionary *)debug objectForKey:@"LastReportTime"]:nil;
            long long delta=[age isKindOfClass:NSNumber.class]?age.longLongValue:-1;
            printf("FXMOTION_DRIVER slot=%u seen=1 pass=%u support=%d age_ns=%lld host_ticks=%llu\n",i,pass,supported,delta,(unsigned long long)host);
        }
        sleep(2);
    }
}
