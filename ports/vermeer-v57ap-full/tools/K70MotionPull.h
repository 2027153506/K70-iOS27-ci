// SPDX-License-Identifier: MIT
// Independent Core Motion pull observation. A second read of the same
// timestamp is not a sample. No HID client opens or authorization changes.
#pragma once
#if !defined(K70_R2_READY) || !defined(K70_R2_CLIENT) || !defined(K70_R2_EARLY)
#error This observer runs in the isolated ready profile only
#endif
typedef struct {K70CMStat valid;unsigned empty,repeat,tries;} K70CMPoll;

static void k70SampleLatest(unsigned slot,K70CMPoll *s,CMLogItem *item,double x,double y,double z){
    ++s->tries;
    if(!item){++s->empty;return;}
    double ts=item.timestamp;
    if(s->valid.hits && ts==s->valid.last){++s->repeat;return;}
    k70RecordCM(slot,&s->valid,nil,ts,x,y,z);
}
static void k70PollHardware(unsigned phase){
    // The same product can have an IOHIDInterface and a DriverKit event
    // service. Inspect the actual matched class; never set support bits.
    typedef kern_return_t (*ClassName)(mach_port_t,char *);
    ClassName copyName=(ClassName)dlsym(RTLD_DEFAULT,"IOObjectGetClass");
    NSArray *product=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",
        @"K70 TCS3720 Illuminance",@"K70 TCS3720 Proximity",@"K70 QMC630x Magnetic Field",
        @"K70 LSM6DSV Inclination"];
    for(unsigned i=0;i<product.count;i++) @autoreleasepool{
        mach_port_t target=k70MotionEntry(@"IOHIDEventDriver",product[i]);
        if(!target)continue;
        char name[256]={0};
        const BOOL known=copyName && !copyName(target,name);
        const unsigned kind=!known?0:!strcmp(name,"AppleUserHIDEventService")?1:
            !strcmp(name,"AppleUserHIDEventDriver")?2:!strcmp(name,"IOHIDEventDriver")?3:4;
        long long mask=k70MotionNumber(k70MotionProperty(target,@"SupportedHIDEventMask"));
        long long interval=k70MotionNumber(k70MotionProperty(target,@"ReportInterval"));
        long long accel=k70MotionNumber(k70MotionProperty(target,@"SupportsAccelEvents"));
        long long gyro=k70MotionNumber(k70MotionProperty(target,@"SupportsGyroEvents"));
        IOObjectRelease(target);
        printf("FXCM_CLASS phase=%u slot=%u kind=%u eventmask=%lld interval=%lld accel=%lld gyro=%lld ms=%llu\n",
            phase,i,kind,mask,interval,accel,gyro,(unsigned long long)(now()*1000));
    }
}
static void k70ReadMotionClient(bool extended){
    if(!extended)return;
    @autoreleasepool{
        k70MotionPeers(0);
        bool ready=k70MotionWait();
        printf("FXCM_BOUND ready=%u ms=%llu\n",(unsigned)ready,(unsigned long long)(now()*1000));
        if(!ready)return;
        k70PollHardware(0);
#if defined(K70_R2_SINK)
        k70MotionQueues(0);
#endif
        CMMotionManager *m=nil;
        K70CMPoll records[3]={0};
        const unsigned slots[]={0,1,4};
        unsigned active=0,available=0,errors=0,loops=0;
        double start=now();
        @try{
            m=[[CMMotionManager alloc] init];
            if(!m){printf("FXCM unavailable=1\n");return;}
            const BOOL a=m.accelerometerAvailable,b=m.gyroAvailable,c=m.magnetometerAvailable;
            available=(a?1:0)|(b?2:0)|(c?16:0);
            printf("FXCM_PULL start=%llu available=0x%x interval_us=100000\n",
                (unsigned long long)(start*1000000),available);
            if(a){m.accelerometerUpdateInterval=0.1;[m startAccelerometerUpdates];}
            if(b){m.gyroUpdateInterval=0.1;[m startGyroUpdates];}
            if(c){m.magnetometerUpdateInterval=0.1;[m startMagnetometerUpdates];}
            for(;available && loops<400 && now()-start<15.0;++loops)@autoreleasepool{
                if(a){
                    CMAccelerometerData *d=m.accelerometerData;
                    CMAcceleration v={0};
                    if(d)v=d.acceleration;
                    k70SampleLatest(0,&records[0],d,v.x,v.y,v.z);
                }
                if(b){
                    CMGyroData *d=m.gyroData;
                    CMRotationRate v={0};
                    if(d)v=d.rotationRate;
                    k70SampleLatest(1,&records[1],d,v.x,v.y,v.z);
                }
                if(c){
                    CMMagnetometerData *d=m.magnetometerData;
                    CMMagneticField v={0};
                    if(d)v=d.magneticField;
                    k70SampleLatest(4,&records[2],d,v.x,v.y,v.z);
                }
#if defined(K70_R2_SINK)
                if(loops%50==0 && loops<=250)k70MotionQueues(1+loops/50);
#endif
                if(loops%100==0){
                    k70MotionPeers(1+loops/100);
                    printf("FXCM_PULL step=%u ms=%llu accel=%u gyro=%u mag=%u\n",loops,
                        (unsigned long long)(now()*1000),records[0].valid.hits,records[1].valid.hits,records[2].valid.hits);
                }
                usleep(40000);
            }
            active=(m.accelerometerActive?1:0)|(m.gyroActive?2:0)|(m.magnetometerActive?16:0);
        }@catch(NSException *failure){(void)failure;++errors;}
        @finally{
            @try{[m stopAccelerometerUpdates];}@catch(NSException *e){(void)e;++errors;}
            @try{[m stopGyroUpdates];}@catch(NSException *e){(void)e;++errors;}
            @try{[m stopMagnetometerUpdates];}@catch(NSException *e){(void)e;++errors;}
            double elapsed=now()-start;
            for(unsigned i=0;i<3;++i){
                K70CMPoll *r=&records[i];
                printf("FXCM_PULL slot=%u tries=%u empty=%u repeat=%u rejected=%u samples=%u\n",
                    slots[i],r->tries,r->empty,r->repeat,r->valid.bad,r->valid.hits);
            }
            printf("FXCM_PULL end=%llu elapsed_us=%llu loops=%u available=0x%x active=0x%x exceptions=%u\n",
                (unsigned long long)(now()*1000000),(unsigned long long)(elapsed*1000000),loops,available,active,errors);
            k70PollHardware(1);
#if defined(K70_R2_SINK)
            k70MotionQueues(7);
#endif
        }
    }
}
