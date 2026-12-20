// SPDX-License-Identifier: MIT
// Read the current report of an already enumerated SSC service only.
// No callback, device open, property setting or event-system subscription.
// A HID return is counted separately from Core Motion and display rotation.
#pragma once
#if !defined(K70_R2_FLOW) || !defined(K70_R2_PULL) || !defined(K70_R2_READY)
#error "Matching requires the isolated SSC reader"
#endif
#import <mach/mach_time.h>
@protocol K70ReadAxis <NSObject>
- (uint64_t)timestamp;
- (uint64_t)senderID;
- (double)accelerometerX;
- (double)accelerometerY;
- (double)accelerometerZ;
- (double)gyroX;
- (double)gyroY;
- (double)gyroZ;
- (double)orientationTiltX;
- (double)orientationTiltY;
- (double)orientationTiltZ;
- (uint32_t)orientationOrientationType;
@end
typedef struct {
    unsigned count,empty,invalid,wrong,old,repeat,missing,exception,samples,zero;
    uint64_t last;
} K70MatchStat;
typedef CFTypeRef (*K70CopyEvent)(CFTypeRef,CFDictionaryRef);
typedef CFTypeRef (*K70ReadService)(CFTypeRef);
typedef uint32_t (*K70EventKind)(CFTypeRef);
typedef struct {
    K70CopyEvent copy;
    K70ReadService registry;
    K70EventKind kind;
    mach_timebase_info_data_t time;
} K70EventReader;

static uint64_t k70RegisteredID(K70EventReader *api,CFTypeRef service){
    id n=(__bridge id)api->registry(service);
    return [n isKindOfClass:NSNumber.class]?[n unsignedLongLongValue]:0;
}
static bool k70ReadAxes(id<K70ReadAxis> e,unsigned slot,double out[3],unsigned *subtype){
#define ALL3(name) ([e respondsToSelector:@selector(name##X)] && [e respondsToSelector:@selector(name##Y)] && [e respondsToSelector:@selector(name##Z)])
    if(slot==0 && ALL3(accelerometer)){
        out[0]=e.accelerometerX;out[1]=e.accelerometerY;out[2]=e.accelerometerZ;
    }else if(slot==1 && ALL3(gyro)){
        out[0]=e.gyroX;out[1]=e.gyroY;out[2]=e.gyroZ;
    }else if(slot==5 && ALL3(orientationTilt) && [e respondsToSelector:@selector(orientationOrientationType)]){
        *subtype=e.orientationOrientationType;
        out[0]=e.orientationTiltX;out[1]=e.orientationTiltY;out[2]=e.orientationTiltZ;
    }else return false;
#undef ALL3
    return true;
}
static void k70ReadCurrent(K70EventReader *api,CFTypeRef ref,uint64_t sid,unsigned slot,
                           unsigned type,K70MatchStat *s){
    ++s->count;
    @try{
        if(!sid || sid!=k70RegisteredID(api,ref)){++s->wrong;return;}
        NSDictionary *match=@{@"EventType":@(type)};
        id<K70ReadAxis> e=CFBridgingRelease(api->copy(ref,(__bridge CFDictionaryRef)match));
        if(!e){++s->empty;return;}
        if(api->kind((__bridge CFTypeRef)e)!=type){++s->invalid;return;}
        if(![e respondsToSelector:@selector(timestamp)] || ![e respondsToSelector:@selector(senderID)]){
            ++s->missing;return;
        }
        if(e.senderID!=sid){++s->wrong;return;}
        uint64_t stamp=e.timestamp,reading=mach_absolute_time();
        if(!stamp || stamp>reading || stamp<s->last){++s->old;return;}
        if(stamp==s->last){++s->repeat;return;}
        const double us=(double)(reading-stamp)*api->time.numer/(api->time.denom*1000.0);
        if(!isfinite(us) || us<0 || us>500000){++s->old;return;}
        double axis[3]={0};
        unsigned subtype=0;
        if(!k70ReadAxes(e,slot,axis,&subtype)){++s->missing;return;}
        for(unsigned j=0;j<3;j++)if(!isfinite(axis[j]) || fabs(axis[j])>10000){++s->invalid;return;}
        s->last=stamp;
        if(!axis[0] && !axis[1] && !axis[2]){++s->zero;return;}
        ++s->samples;
        printf("FXSSC_EVENT slot=%u type=%u subtype=%u seq=%u ticks=%llu age_us=%u x=%.6f y=%.6f z=%.6f\n",
               slot,type,subtype,s->samples,(unsigned long long)stamp,(unsigned)us,axis[0],axis[1],axis[2]);
    }@catch(NSException *e){(void)e;++s->exception;}
}
// list and its entries remain owned by the simple client's inventory
// for the entire observation. Duplicate products are never read.
static void k70ObserveMatched(CFArrayRef list,unsigned pass,unsigned found,unsigned duplicate,
                              CFTypeRef (*property)(CFTypeRef,CFStringRef)){
    if(pass!=1 || !list || !property)return;
    K70EventReader api={0};
    api.copy=(K70CopyEvent)dlsym(RTLD_DEFAULT,"IOHIDServiceClientCopyMatchingEvent");
    api.registry=(K70ReadService)dlsym(RTLD_DEFAULT,"IOHIDServiceClientGetRegistryID");
    api.kind=(K70EventKind)dlsym(RTLD_DEFAULT,"IOHIDEventGetType");
    unsigned exports=(api.copy?1:0)|(api.registry?2:0)|(api.kind?4:0);
    if(exports!=7 || mach_timebase_info(&api.time) || !api.time.denom || !api.time.numer){
        printf("FXSSC_MATCH exports=0x%x available=0\n",exports);return;
    }
    const unsigned slot[]={0,1,5},usage[]={115,122,138},type[]={13,20,10};
    NSArray *products=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",
                        @"K70 LSM6DSV Inclination"];
    unsigned eligible=0;
    CFTypeRef refs[3]={0};
    uint64_t ids[3]={0};
    K70MatchStat stats[3]={0};
    @try{
        for(CFIndex i=0;i<CFArrayGetCount(list);i++) @autoreleasepool{
            CFTypeRef ref=CFArrayGetValueAtIndex(list,i);
            if(!ref || ![CFBridgingRelease(property(ref,CFSTR("Transport"))) isEqual:@"SSC"])continue;
            id product=CFBridgingRelease(property(ref,CFSTR("Product")));
            if(![product isKindOfClass:NSString.class])continue;
            NSUInteger j=[products indexOfObject:product];
            if(j>=3)continue;
            const unsigned bit=1u<<slot[j];
            if(!(bit&found) || (duplicate&bit) ||
               k70MotionNumber(CFBridgingRelease(property(ref,CFSTR("Built-In"))))!=1 ||
               k70MotionNumber(CFBridgingRelease(property(ref,CFSTR("PrimaryUsagePage"))))!=32 ||
               k70MotionNumber(CFBridgingRelease(property(ref,CFSTR("PrimaryUsage"))))!=usage[j])continue;
            uint64_t sid=k70RegisteredID(&api,ref);
            if(!sid)continue;
            if(refs[j]){printf("FXSSC_MATCH ambiguous=1\n");return;}
            for(unsigned n=0;n<3;n++)if(ids[n]==sid){printf("FXSSC_MATCH alias=1\n");return;}
            refs[j]=ref;ids[j]=sid;eligible|=bit;
        }
        const double start=now();
        printf("FXSSC_MATCH exports=0x%x mask=0x%x duplicates=0x%x eligible=0x%x ms=%llu\n",
               exports,found,duplicate,eligible,(unsigned long long)(start*1000));
        for(unsigned n=0;eligible && n<12 && now()-start<2.4;n++){
            for(unsigned j=0;j<3;j++) @autoreleasepool{
                if(!refs[j] || stats[j].exception || stats[j].wrong || stats[j].invalid || stats[j].missing)continue;
                k70ReadCurrent(&api,refs[j],ids[j],slot[j],type[j],&stats[j]);
            }
            if(n<11)usleep(120000);
        }
        for(unsigned j=0;j<3;j++)if(refs[j]){
            const K70MatchStat *s=&stats[j];
            printf("FXSSC_RESULT slot=%u type=%u tries=%u empty=%u invalid=%u wrong=%u stale=%u repeat=%u missing=%u exception=%u zero=%u samples=%u\n",
                   slot[j],type[j],s->count,s->empty,s->invalid,s->wrong,s->old,s->repeat,s->missing,s->exception,s->zero,s->samples);
        }
        printf("FXSSC_MATCH end=1 elapsed_us=%llu\n",(unsigned long long)((now()-start)*1000000));
    }@catch(NSException *ex){(void)ex;printf("FXSSC_MATCH failed=1\n");}
}
