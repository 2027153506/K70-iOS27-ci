// SPDX-License-Identifier: MIT
// Only the isolated reader opts in. No raw HID client, feature writes,
// event injection, process control, or changes to authorization.
#pragma once
#if !defined(K70_R2_EARLY) || !defined(K70_R2_CLIENT)
#error Ready check is limited to the early reader
#endif
#if defined(K70_R2_FLOW)
#include "K70MotionFlow.h"
#endif
static long long k70MotionNumber(id value){
    return [value isKindOfClass:NSNumber.class]?[value longLongValue]:-1;
}
static id k70MotionProperty(mach_port_t entry,NSString *key){
    if(!entry)return nil;
    return CFBridgingRelease(IORegistryEntryCreateCFProperty(entry,(__bridge CFStringRef)key,NULL,0));
}
static mach_port_t k70MotionEntry(NSString *className,NSString *product){
    NSDictionary *query=@{@"IOProviderClass":className,
        @"IOPropertyMatch":@{@"Product":product,@"Transport":@"SSC"}};
    return IOServiceGetMatchingService(MACH_PORT_NULL,(__bridge_retained CFDictionaryRef)query);
}
// Do not equate an incomplete process list, an allocation failure or an
// undersized sysctl buffer with absence. A visible name proves no delivery.
static void k70MotionPeers(unsigned pass){
    int mib[]={CTL_KERN,KERN_PROC,KERN_PROC_ALL,0};
    int error=0,visible=0,self=0,back=0,shell=0,loc=0;
    unsigned attempt=0;
    for(;attempt<3;attempt++){
        size_t needed=0;
        if(sysctl(mib,4,NULL,&needed,NULL,0)){error=errno;break;}
        if(!needed || needed>16*1024*1024){error=EOVERFLOW;break;}
        const size_t cap=needed+64*sizeof(struct kinfo_proc);
        struct kinfo_proc *list=malloc(cap);
        if(!list){error=ENOMEM;break;}
        size_t n=cap;
        int result=sysctl(mib,4,list,&n,NULL,0);
        error=result?errno:0;
        if(result || !n || n>cap || n%sizeof(*list)){
            free(list);
            if(error==ENOMEM && attempt<2)continue;
            if(!error)error=EIO;
            break;
        }
        visible=(int)(n/sizeof(*list));
        for(int i=0;i<visible;i++){
            const struct extern_proc *p=&list[i].kp_proc;
            self|=p->p_pid==getpid();
            back|=!strncmp(p->p_comm,"backboardd",MAXCOMLEN);
            shell|=!strncmp(p->p_comm,"SpringBoard",MAXCOMLEN);
            loc|=!strncmp(p->p_comm,"locationd",MAXCOMLEN);
        }
        free(list);
        break;
    }
    printf("FXCM_PEERS pass=%u errno=%d tries=%u visible=%d own=%d shell=%d back=%d loc=%d ms=%llu\n",
           pass,error,attempt+1,visible,self,self?shell:-1,self?back:-1,self?loc:-1,
           (unsigned long long)(now()*1000));
}
static bool k70MotionWait(void){
    NSArray *product=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",
                       @"K70 LSM6DSV Inclination"];
    NSArray *content=@[@"Accel",@"Gyro",@"DeviceOrientation"];
    long long previous[3]={-1,-1,-1};
#if defined(K70_R2_FLOW)
    typedef kern_return_t (*ReadClass)(mach_port_t,char *);
    typedef kern_return_t (*ReadID)(mach_port_t,uint64_t *);
    ReadClass readClass=(ReadClass)dlsym(RTLD_DEFAULT,"IOObjectGetClass");
    ReadID readID=(ReadID)dlsym(RTLD_DEFAULT,"IORegistryEntryGetRegistryEntryID");
    K70ReportWindow seen[2]={{0}};
#endif
    double deadline=now()+22;
    for(unsigned pass=0;pass<23 && now()<deadline;pass++) @autoreleasepool {
        unsigned mask=0,flow=0;
        for(unsigned i=0;i<3;i++){
            mach_port_t iface=k70MotionEntry(@"IOHIDInterface",product[i]);
            id state=k70MotionProperty(iface,@"DebugState");
            long long runs=[state isKindOfClass:NSDictionary.class]?
                k70MotionNumber([(NSDictionary*)state objectForKey:@"ReportAvailableRuns"]):-1;
#if defined(K70_R2_FLOW)
            long long fast=k70MotionNumber(k70MotionProperty(iface,@"SupportsIOFastPath"));
#endif
            if(iface)IOObjectRelease(iface);
            mach_port_t driver=k70MotionEntry(@"IOHIDEventDriver",product[i]);
            id objects=k70MotionProperty(driver,content[i]);
            bool parsed=[objects isKindOfClass:NSDictionary.class] && [(NSDictionary*)objects count]>0;
            const unsigned slot=i==2?5:i;
            if(parsed)mask|=1u<<slot;
            if(runs>previous[i] && previous[i]>=0)flow|=1u<<slot;
#if defined(K70_R2_FLOW)
            if(i<2){
                uint64_t entry=0;
                char cls[256]={0};
                int native=driver && readClass && !readClass(driver,cls) && !strcmp(cls,"IOHIDEventDriver");
                if(!driver || !readID || readID(driver,&entry))entry=0;
                int support=(int)k70MotionNumber(k70MotionProperty(driver,i?@"SupportsGyroEvents":@"SupportsAccelEvents"));
                uint64_t begin=(uint64_t)(now()*1e9);
                id dbg=k70MotionProperty(driver,@"DebugState");
                uint64_t end=(uint64_t)(now()*1e9);
                long long age=[dbg isKindOfClass:NSDictionary.class]?
                    k70MotionNumber([(NSDictionary*)dbg objectForKey:@"LastReportTime"]):-1;
                int moved=k70ReportMoved(&seen[i],entry,native,support,parsed,begin,end,age);
                // DriverKit runs and kernel report times are different sources.
                if(native){
                    flow&=~(1u<<slot);
                    if(moved)flow|=1u<<slot;
                }
                printf("FXCM_FLOW pass=%u slot=%u fast=%lld entry=%llu native=%d support=%d parsed=%d begin=%llu end=%llu age=%lld moved=%d\n",
                     pass,slot,fast,(unsigned long long)entry,native,support,(int)parsed,
                     (unsigned long long)begin,(unsigned long long)end,age,moved);
            }
#endif
            previous[i]=runs;
            if(parsed && (pass<6 || (mask&3)==3 || pass%5==0)){
                id sensors=k70MotionProperty(driver,@"SensorProperties");
                id report=[sensors isKindOfClass:NSDictionary.class]?[(NSDictionary*)sensors objectForKey:@"ReportInterval"]:nil;
                int feature=!report?-1:[report isKindOfClass:NSDictionary.class]?1:
                    [report isKindOfClass:NSNumber.class]?2:0;
                printf("FXCM_REG pass=%u slot=%u runs=%lld supported=%lld eventmask=%lld feature=%d interval=%lld accel=%lld gyro=%lld ms=%llu\n",
                    pass,slot,runs,k70MotionNumber(k70MotionProperty(driver,@"SensorPropertySupported")),
                    k70MotionNumber(k70MotionProperty(driver,@"SupportedHIDEventMask")),feature,
                    k70MotionNumber(k70MotionProperty(driver,@"ReportInterval")),
                    k70MotionNumber(k70MotionProperty(driver,@"SupportsAccelEvents")),
                    k70MotionNumber(k70MotionProperty(driver,@"SupportsGyroEvents")),(unsigned long long)(now()*1000));
            }
            if(driver)IOObjectRelease(driver);
        }
        bool ready=(mask&flow&3)==3;
        printf("FXCM_WAIT pass=%u driver=0x%x flow=0x%x ready=%u ms=%llu\n",pass,mask,flow,
               (unsigned)ready,(unsigned long long)(now()*1000));
        if(ready)return true;
        sleep(1);
    }
    return false;
}
