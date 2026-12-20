// SPDX-License-Identifier: MIT
// Diagnostic client for this board's three motion streams ONLY. No
// event-system subscription. Never match keyboard, digitizer or Apple
// input devices. Incompletely identified providers get no open request.
#pragma once
#if !defined(K70_R2_MATCH) || !defined(K70_R2_FLOW)
#error "Use only with the isolated sensor observer"
#endif
typedef void (*K70AxisCallback)(void *,int,void *,unsigned,uint32_t,uint8_t *,CFIndex,uint64_t);
typedef struct {
    uint64_t when,last,first,oldest,digest;
    unsigned slot,active,errors,repeat,stale,count,flat;
    uint8_t bytes[12];
    CFTypeRef device;
    mach_timebase_info_data_t time;
} K70AxisRead;
static K70AxisRead k70AxisWindows[3];
static void k70MotionInput(void *context,int err,void *sender,unsigned type,uint32_t report,
                           uint8_t *src,CFIndex n,uint64_t stamp){
    K70AxisRead *r=context;
    if(!r || !r->active)return;
    if(err || !r->device || sender!=r->device || report || type || !src ||
       n!=sizeof r->bytes || !stamp || !r->time.denom || stamp<r->last){++r->errors;return;}
    if(stamp==r->last){++r->repeat;return;}
    const uint64_t nowTick=mach_absolute_time();
    if(stamp<r->when || nowTick<stamp){++r->stale;return;}
    const double age=(nowTick-stamp)*(double)r->time.numer/(r->time.denom*1000.0);
    if(!isfinite(age) || age>500000){++r->stale;return;}
    int32_t a[3]={0};
    memcpy(a,src,sizeof a);
    const int32_t bound=r->slot==5?9000:10000000;
    for(unsigned i=0;i<3;i++)if(a[i]>bound || a[i]<-bound){++r->errors;return;}
    if(!r->count)r->first=stamp;
    r->last=stamp;
    r->oldest=MAX(r->oldest,(uint64_t)age);
    if(!a[0] && !a[1] && !a[2])++r->flat;
    for(unsigned i=0;i<3;i++)r->digest=(r->digest^(uint32_t)a[i])*1099511628211ULL;
    ++r->count;
    if(r->count<=8 || !(r->count%20))
        printf("FXAXIS_DATA slot=%u seq=%u stamp=%llu age_us=%u x=%d y=%d z=%d\n",
               r->slot,r->count,(unsigned long long)stamp,(unsigned)age,a[0],a[1],a[2]);
}
static void k70ObservePhysicalAxes(unsigned pass){
    if(pass!=1)return;
    CFTypeRef (*create)(CFAllocatorRef,mach_port_t)=dlsym(RTLD_DEFAULT,"IOHIDDeviceCreate");
    int (*openDevice)(CFTypeRef,unsigned)=dlsym(RTLD_DEFAULT,"IOHIDDeviceOpen");
    int (*closeDevice)(CFTypeRef,unsigned)=dlsym(RTLD_DEFAULT,"IOHIDDeviceClose");
    mach_port_t (*service)(CFTypeRef)=dlsym(RTLD_DEFAULT,"IOHIDDeviceGetService");
    void (*attach)(CFTypeRef,uint8_t *,CFIndex,K70AxisCallback,void *)=
        dlsym(RTLD_DEFAULT,"IOHIDDeviceRegisterInputReportWithTimeStampCallback");
    void (*schedule)(CFTypeRef,CFRunLoopRef,CFStringRef)=dlsym(RTLD_DEFAULT,"IOHIDDeviceScheduleWithRunLoop");
    void (*unschedule)(CFTypeRef,CFRunLoopRef,CFStringRef)=dlsym(RTLD_DEFAULT,"IOHIDDeviceUnscheduleFromRunLoop");
    int (*getName)(mach_port_t,char *)=dlsym(RTLD_DEFAULT,"IOObjectGetClass");
    int (*getID)(mach_port_t,uint64_t *)=dlsym(RTLD_DEFAULT,"IORegistryEntryGetRegistryEntryID");
    mach_timebase_info_data_t time={0};
    unsigned mask=(!!create)|(!!openDevice<<1)|(!!closeDevice<<2)|(!!service<<3)|(!!attach<<4)|
        (!!schedule<<5)|(!!unschedule<<6)|(!!getName<<7)|(!!getID<<8);
    printf("FXAXIS_OPEN exports=0x%x\n",mask);
    if(mask!=511 || mach_timebase_info(&time) || !time.numer || !time.denom)return;
    const unsigned slot[]={0,1,5},usage[]={115,122,138};
    NSArray *products=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",@"K70 LSM6DSV Inclination"];
    CFRunLoopRef loop=CFRunLoopGetCurrent();
    CFStringRef mode=CFSTR("org.unixnu.k70.motion.observation");
    unsigned ok=0;
    if(!loop)return;
    @try{
        for(unsigned j=0;j<3;j++) @autoreleasepool{
            K70AxisRead *w=&k70AxisWindows[j];
            if(w->device || w->when)continue;
            mach_port_t entry=k70MotionEntry(@"K70MotionHid",products[j]);
            if(!entry){printf("FXAXIS_DEVICE slot=%u match=0\n",slot[j]);continue;}
            @try{
                char name[256]={0};
                uint64_t sid=0,owner=0;
                const bool right=!getName(entry,name) && !strcmp(name,"K70MotionHid") &&
                    !getID(entry,&sid) && sid && [k70MotionProperty(entry,@"Product") isEqual:products[j]] &&
                    [k70MotionProperty(entry,@"Transport") isEqual:@"SSC"];
                long long built=k70MotionNumber(k70MotionProperty(entry,@"Built-In"));
                long long page=k70MotionNumber(k70MotionProperty(entry,@"PrimaryUsagePage"));
                long long use=k70MotionNumber(k70MotionProperty(entry,@"PrimaryUsage"));
                long long bytes=k70MotionNumber(k70MotionProperty(entry,@"MaxInputReportSize"));
                printf("FXAXIS_DEVICE slot=%u match=%u local=%lld page=%lld usage=%lld size=%lld\n",
                    slot[j],(unsigned)right,built,page,use,bytes);
                if(!right || built!=1 || page!=32 || use!=usage[j] || bytes!=12)continue;
                w->device=create(kCFAllocatorDefault,entry);
                if(!w->device || !service(w->device) || getID(service(w->device),&owner) || owner!=sid){
                    printf("FXAXIS_PROVIDER slot=%u same=0\n",slot[j]);continue;
                }
                const int status=openDevice(w->device,0);
                printf("FXAXIS_PROVIDER slot=%u same=1 open=%d\n",slot[j],status);
                if(status)continue;
                w->time=time;w->slot=slot[j];w->when=mach_absolute_time();w->active=1;
                attach(w->device,w->bytes,sizeof w->bytes,k70MotionInput,w);
                schedule(w->device,loop,mode);
                ok|=1u<<slot[j];
            }@finally{IOObjectRelease(entry);}
        }
        double start=now();
        for(unsigned i=0;ok && i<256 && now()-start<2.5;i++){
            int reason=CFRunLoopRunInMode(mode,0.05,false);
            if(reason==kCFRunLoopRunFinished || reason==kCFRunLoopRunStopped)break;
        }
        printf("FXAXIS_WAIT opened=0x%x elapsed_us=%llu\n",ok,(unsigned long long)((now()-start)*1000000));
    }@catch(NSException *e){(void)e;printf("FXAXIS_WAIT exception=1\n");}
    @finally{
        for(unsigned j=0;j<3;j++){
            K70AxisRead *w=&k70AxisWindows[j];
            if(!w->device)continue;
            if(w->active){
                w->active=0;
                unschedule(w->device,loop,mode);
                attach(w->device,w->bytes,sizeof w->bytes,NULL,NULL);
                int status=closeDevice(w->device,0);
                printf("FXAXIS_END slot=%u samples=%u errors=%u repeat=%u old=%u zero=%u first=%llu last=%llu max_us=%llu check=0x%llx close=%d\n",
                    w->slot,w->count,w->errors,w->repeat,w->stale,w->flat,(unsigned long long)w->first,
                    (unsigned long long)w->last,(unsigned long long)w->oldest,(unsigned long long)w->digest,status);
            }
            CFRelease(w->device);w->device=NULL;
        }
    }
}
