// Public consumer on a diagnostic boot only. No health, activity, location,
// historical samples, authorisation changes or fallback data sources.
#pragma once
#import <CoreMotion/CMMotionManager.h>
#include <math.h>
#if defined(K70_R2_READY)
#include "K70MotionReady.h"
#endif
#if defined(K70_R2_MATCH)
#include "K70MotionMatch.h"
#endif
#if defined(K70_R2_PHYSICAL)
#include "K70MotionPhysical.h"
#endif
#if defined(K70_R2_SINK)
#include "K70MotionSink.h"
#endif
typedef struct {unsigned hits,bad,errors;double last;} K70CMStat;
static void k70RecordCM(unsigned slot,K70CMStat *r,NSError *failure,double ts,double x,double y,double z){
    if(failure){
        if(++r->errors<=3)printf("FXCM error slot=%u code=%ld\n",slot,(long)failure.code);
        return;
    }
    double up=[NSProcessInfo processInfo].systemUptime;
    if(!isfinite(ts) || ts<=0 || ts<=r->last || ts>up+0.5 || ts<up-2 ||
       !isfinite(x) || !isfinite(y) || !isfinite(z) ||
       fabs(x)>10000 || fabs(y)>10000 || fabs(z)>10000){++r->bad;return;}
    r->last=ts;
    if(++r->hits<=150)printf("FXCM sample slot=%u seq=%u ts_us=%llu up_us=%llu x=%.6f y=%.6f z=%.6f\n",
        slot,r->hits,(unsigned long long)(ts*1000000),(unsigned long long)(up*1000000),x,y,z);
}
#if defined(K70_R2_EARLY)
// Finish before the RAM-only safety reserve can close the test session.
static const double k70InventoryAt=44.0,k70ClientAt=51.0;
#else
static const double k70InventoryAt=125.0,k70ClientAt=135.0;
#endif
// Read-only service inventory via the standard simple client. No system
// event monitoring, property writes, user-client opening or entitlement changes.
static void k70MotionInventory(unsigned pass) {
    CFTypeRef (*create)(CFAllocatorRef)=dlsym(RTLD_DEFAULT,"IOHIDEventSystemClientCreateSimpleClient");
    CFArrayRef (*services)(CFTypeRef)=dlsym(RTLD_DEFAULT,"IOHIDEventSystemClientCopyServices");
    CFTypeRef (*property)(CFTypeRef,CFStringRef)=dlsym(RTLD_DEFAULT,"IOHIDServiceClientCopyProperty");
    if(!create || !services || !property){printf("FXCM_META exports=0\n");return;}
    CFTypeRef client=create(kCFAllocatorDefault);
    if(!client){printf("FXCM_META client=0\n");return;}
    CFArrayRef list=services(client);
    unsigned found=0,duplicate=0;
    NSArray *products=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",
        @"K70 TCS3720 Illuminance",@"K70 TCS3720 Proximity",@"K70 QMC630x Magnetic Field",
        @"K70 LSM6DSV Inclination"];
    if(list)for(CFIndex i=0;i<CFArrayGetCount(list);i++) @autoreleasepool {
        CFTypeRef service=CFArrayGetValueAtIndex(list,i);
        if(!service)continue;
        id transport=CFBridgingRelease(property(service,CFSTR("Transport")));
        if(![transport isEqual:@"SSC"])continue;
        id product=CFBridgingRelease(property(service,CFSTR("Product")));
        if(![product isKindOfClass:NSString.class])continue;
        NSUInteger slot=[products indexOfObject:product];
        if(slot>=products.count)continue;
        if(found&(1u<<slot))duplicate|=1u<<slot;
        found|=1u<<slot;
        int values[5]={-1,-1,-1,-1,-1};
        NSArray *names=@[@"Built-In",@"PrimaryUsagePage",@"PrimaryUsage",@"ReportInterval",@"BatchInterval"];
        for(unsigned j=0;j<5;j++){
            id n=CFBridgingRelease(property(service,(__bridge CFStringRef)names[j]));
            if([n isKindOfClass:NSNumber.class])values[j]=[n intValue];
        }
        printf("FXCM_META pass=%u slot=%lu built_in=%d page=%d usage=%d interval=%d batch=%d\n",
            pass,(unsigned long)slot,values[0],values[1],values[2],values[3],values[4]);
#if defined(K70_R2_EARLY)
        // Only query these named SSC services. Distinguish a missing
        // field from an explicit zero and an unparsed HID feature.
        NSArray *keys=@[@"SensorPropertySupported",@"SupportedHIDEventMask",
                        @"SupportsAccelEvents",@"SupportsGyroEvents"];
        long long caps[4]={-1,-1,-1,-1};
        for(unsigned j=0;j<4;j++){
            id n=CFBridgingRelease(property(service,(__bridge CFStringRef)keys[j]));
            if([n isKindOfClass:NSNumber.class])caps[j]=[n longLongValue];
        }
        id sensor=CFBridgingRelease(property(service,CFSTR("SensorProperties")));
        int hasRate=[sensor isKindOfClass:NSDictionary.class]?
            (int)([(NSDictionary *)sensor objectForKey:@"ReportInterval"]!=nil):-1;
        printf("FXCM_CAP pass=%u slot=%lu supported=%lld eventmask=%lld accel=%lld gyro=%lld feature=%d\n",
            pass,(unsigned long)slot,caps[0],caps[1],caps[2],caps[3],hasRate);
#endif
    }
    printf("FXCM_META pass=%u list=%d mask=0x%x duplicate=0x%x ms=%llu\n",pass,list!=NULL,found,duplicate,(unsigned long long)(now()*1000));
#if defined(K70_R2_MATCH)
    k70ObserveMatched(list,pass,found,duplicate,property);
#endif
    if(list)CFRelease(list);
    CFRelease(client);
#if defined(K70_R2_PHYSICAL)
    k70ObservePhysicalAxes(pass);
#endif
}
#if defined(K70_R2_PULL)
#include "K70MotionPull.h"
#else
static void k70ReadMotionClient(bool extended) {
    @autoreleasepool {
#if defined(K70_R2_READY)
        if(!extended)return;
        k70MotionPeers(0);
        bool ready=k70MotionWait();
        k70MotionPeers(1);
        printf("FXCM_BOUND ready=%u ms=%llu\n",(unsigned)ready,(unsigned long long)(now()*1000));
        if(!ready)return;
#endif
        printf("FXCM request ms=%llu locationd=%d\n",(unsigned long long)(now()*1000),findProcPid("locationd"));
        CMMotionManager *m=nil;
        NSOperationQueue *q=[[NSOperationQueue alloc] init];q.maxConcurrentOperationCount=1;
        __block K70CMStat acc={0},gyro={0},mag={0};
        @try {
            m=[[CMMotionManager alloc] init];
            if(!m){printf("FXCM unavailable=1\n");return;}
            BOOL a=m.accelerometerAvailable,b=m.gyroAvailable,c=m.magnetometerAvailable;
            printf("FXCM available accel=%d gyro=%d mag=%d\n",a,b,c);
            if(a){
                m.accelerometerUpdateInterval=0.1;
                [m startAccelerometerUpdatesToQueue:q withHandler:^(CMAccelerometerData *d,NSError *e){
                    CMAcceleration v=d.acceleration;k70RecordCM(0,&acc,e,d.timestamp,v.x,v.y,v.z);
                }];
            }
            if(b){
                m.gyroUpdateInterval=0.1;
                [m startGyroUpdatesToQueue:q withHandler:^(CMGyroData *d,NSError *e){
                    CMRotationRate v=d.rotationRate;k70RecordCM(1,&gyro,e,d.timestamp,v.x,v.y,v.z);
                }];
            }
            if(c){
                m.magnetometerUpdateInterval=0.1;
                [m startMagnetometerUpdatesToQueue:q withHandler:^(CMMagnetometerData *d,NSError *e){
                    CMMagneticField v=d.magneticField;k70RecordCM(4,&mag,e,d.timestamp,v.x,v.y,v.z);
                }];
            }
            if(a || b || c){
                if(extended){
#if defined(K70_R2_READY)
                    const unsigned windows=3,seconds=5;
#else
                    const unsigned windows=8,seconds=10;
#endif
                    for(unsigned step=1;step<=windows;step++){
                        sleep(seconds);
#if defined(K70_R2_READY)
                        k70MotionPeers(step+1);
#endif
                        [q addOperationWithBlock:^{
                            printf("FXCM tick step=%u ms=%llu accel=%u gyro=%u mag=%u locationd=%d\n",step,
                                (unsigned long long)(now()*1000),acc.hits,gyro.hits,mag.hits,findProcPid("locationd"));
                        }];
                    }
                }else sleep(14);
            }
            printf("FXCM active accel=%d gyro=%d mag=%d\n",m.accelerometerActive,m.gyroActive,m.magnetometerActive);
        } @catch(NSException *exception){
            (void)exception;printf("FXCM exception=1\n");
        } @finally {
            [m stopAccelerometerUpdates];[m stopGyroUpdates];[m stopMagnetometerUpdates];
#if defined(K70_R2_READY)
            [q addBarrierBlock:^{
#else
            [q addOperationWithBlock:^{
#endif
                printf("FXCM end accel=%u gyro=%u mag=%u rejected=%u errors=%u ms=%llu\n",
                    acc.hits,gyro.hits,mag.hits,acc.bad+gyro.bad+mag.bad,acc.errors+gyro.errors+mag.errors,(unsigned long long)(now()*1000));
            }];
        }
    }
}
#endif
