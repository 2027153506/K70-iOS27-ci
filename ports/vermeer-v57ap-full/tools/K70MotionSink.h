// SPDX-License-Identifier: MIT
// Read aggregate enqueue statistics of the three on-board motion
// services only. Never open a HID device or subscribe to events.
#pragma once
#if !defined(K70_R2_MATCH) || !defined(K70_R2_PULL) || defined(K70_R2_PHYSICAL)
#error "Motion delivery requires the isolated registry-only profile"
#endif
static void k70MotionQueues(unsigned pass){
    typedef int (*List)(mach_port_t,const char *,mach_port_t *);
    typedef mach_port_t (*Next)(mach_port_t);
    typedef int (*Name)(mach_port_t,char *);
    typedef int (*Number)(mach_port_t,uint64_t *);
    List children=(List)dlsym(RTLD_DEFAULT,"IORegistryEntryGetChildIterator");
    List parent=(List)dlsym(RTLD_DEFAULT,"IORegistryEntryGetParentEntry");
    Next nextEntry=(Next)dlsym(RTLD_DEFAULT,"IOIteratorNext");
    Name getName=(Name)dlsym(RTLD_DEFAULT,"IOObjectGetClass");
    Number getID=(Number)dlsym(RTLD_DEFAULT,"IORegistryEntryGetRegistryEntryID");
    unsigned api=(!!children)|(!!parent<<1)|(!!nextEntry<<2)|(!!getName<<3)|(!!getID<<4);
    if(api!=31){printf("FXSINK_API pass=%u available=%u\n",pass,api);return;}
    NSArray *products=@[@"K70 LSM6DSV Acceleration",@"K70 LSM6DSV Angular Velocity",@"K70 LSM6DSV Inclination"];
    NSArray *keys=@[@"Accel",@"Gyro",@"DeviceOrientation"];
    const unsigned slot[]={0,1,5},usage[]={115,122,138},axis[]={0x453,0x457,0x47f};
    for(unsigned j=0;j<3;j++) @autoreleasepool{
        mach_port_t e=k70MotionEntry(@"IOHIDEventDriver",products[j]),it=0;
        if(!e){printf("FXSINK_SKIP pass=%u slot=%u cause=1\n",pass,slot[j]);continue;}
        @try{
            char c[256]={0};
            uint64_t sid=0;
            if(getName(e,c) || strcmp(c,"AppleUserHIDEventService") || getID(e,&sid) || !sid ||
               ![k70MotionProperty(e,@"Product") isEqual:products[j]] ||
               ![k70MotionProperty(e,@"Transport") isEqual:@"SSC"] ||
               k70MotionNumber(k70MotionProperty(e,@"Built-In"))!=1 ||
               k70MotionNumber(k70MotionProperty(e,@"PrimaryUsagePage"))!=32 ||
               k70MotionNumber(k70MotionProperty(e,@"PrimaryUsage"))!=usage[j]){
                printf("FXSINK_SKIP pass=%u slot=%u cause=2\n",pass,slot[j]);continue;
            }
            unsigned parsed=0,duplicates=0,clients=0,seen=0;
            id group=k70MotionProperty(e,keys[j]);
            id els=[group isKindOfClass:NSDictionary.class]?[group objectForKey:@"Elements"]:nil;
            if([els isKindOfClass:NSArray.class] && [els count]<=32){
                for(id item in (NSArray *)els)if([item isKindOfClass:NSDictionary.class]){
                    long long u=k70MotionNumber([item objectForKey:@"Usage"]);
                    if(k70MotionNumber([item objectForKey:@"UsagePage"])!=32 ||
                       u<axis[j] || u>axis[j]+2)continue;
                    unsigned bit=1u<<(u-axis[j]);duplicates|=parsed&bit;parsed|=bit;
                }
            }
            int rc=children(e,"IOService",&it);
            if(!rc && it)for(;seen<8;seen++){
                mach_port_t node=nextEntry(it);
                if(!node)break;
                mach_port_t upstream=0;
                @try{
                    uint64_t owner=0,client=0;
                    char cls[256]={0};
                    if(getName(node,cls) || strcmp(cls,"IOHIDEventServiceUserClient") ||
                       parent(node,"IOService",&upstream) || !upstream ||
                       getID(upstream,&owner) || owner!=sid || getID(node,&client) || !client)continue;
                    ++clients;
                    uint64_t before=(uint64_t)(now()*1e6);
                    id v=k70MotionProperty(node,@"DebugState");
                    uint64_t after=(uint64_t)(now()*1e6);
                    NSDictionary *d=[v isKindOfClass:NSDictionary.class]?v:nil;
                    // The event count is updated before attempting to queue.
                    // A nonzero count alone does not imply consumption.
                    printf("FXSINK_Q pass=%u slot=%u service=%llu client=%llu us=%llu,%llu dict=%d attempt=%lld drop=%lld type=%lld age_ns=%lld\n",
                        pass,slot[j],(unsigned long long)sid,(unsigned long long)client,
                        (unsigned long long)before,(unsigned long long)after,(int)(d!=nil),
                        k70MotionNumber(d[@"EnqueueEventCount"]),k70MotionNumber(d[@"DroppedEventCount"]),
                        k70MotionNumber(d[@"LastEventType"]),k70MotionNumber(d[@"LastEventTime"]));
#if defined(K70_R2_QUEUE_POS)
                    // The dictionary was already fetched from this exact
                    // client. Only report relative positions, never contents.
                    // They are independent reads. Equality at one instant
                    // cannot demonstrate progress or identify a consumer.
                    id object=d[@"EventQueue"];
                    NSDictionary *q=[object isKindOfClass:NSDictionary.class]?object:nil;
                    printf("FXSINK_POS pass=%u slot=%u service=%llu client=%llu us=%llu,%llu queue=%d head=%lld tail=%lld notifications=%lld\n",
                        pass,slot[j],(unsigned long long)sid,(unsigned long long)client,
                        (unsigned long long)before,(unsigned long long)after,(int)(q!=nil),
                        k70MotionNumber(q[@"head"]),k70MotionNumber(q[@"tail"]),
                        k70MotionNumber(q[@"NotificationCount"]));
#endif
                }@finally{
                    if(upstream)IOObjectRelease(upstream);
                    IOObjectRelease(node);
                }
            }
            printf("FXSINK_META pass=%u slot=%u entry=%llu elements=0x%x duplicates=0x%x rc=%d iter=%d seen=%u clients=%u\n",
                pass,slot[j],(unsigned long long)sid,parsed,duplicates,rc,(int)(it!=0),seen,clients);
        }@catch(NSException *err){(void)err;printf("FXSINK_SKIP pass=%u slot=%u cause=3\n",pass,slot[j]);}
        @finally{if(it)IOObjectRelease(it);IOObjectRelease(e);}
    }
}
