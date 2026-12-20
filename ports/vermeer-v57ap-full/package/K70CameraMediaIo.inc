// SPDX-License-Identifier: BSD-2-Clause-Patent
// The host may run the board's normal Iris firmware self-test. Retain
// no lock while waiting. Stages 1-4 never change clocks. A later,
// separately built stage can qualify the existing supply for CAM_CC.
static void mediaCompare(Watch &w){
    if(!VideoState::read(native_video_stats).cold() || !isolated() || !padsFree(w))return;
#if defined(K70_RX_BIND)
    // Wire the pages on the worker before the video power window. All
    // physical segment checks run outside the global SMMU lock.
    if(reserveReceivePool() || !VideoState::read(native_video_stats).cold() || !padsFree(w)){
        releaseReceivePool();
        showMemory();
        return;
    }
#endif
    printf("[k70-imx-mediapre] cold=1 own_votes=0 frames=0\n");
    int result=-1;
    Supply::Identity id={};
    Supply::Monitor post={};
    unsigned polls=0;
#if defined(K70_RX_LIVE)
    unsigned autoArg=0;
    PE_parse_boot_argn("camlive-auto",&autoArg,sizeof autoArg);
    unsigned waitTicks=0;
    bool autoTriggered=false;
    while(!__atomic_load_n(&gLiveShutdown,__ATOMIC_ACQUIRE)){
        if(!autoTriggered && autoArg==1 && waitTicks>=200 && (waitTicks%10)==0){
            SupplyReader sr={w};
            uint8_t lo=0,hi=0;
            unsigned mv=0;
            if(!sr.fetch(Supply::Slots[1],0x40,&lo) && !sr.fetch(Supply::Slots[1],0x41,&hi))
                mv=unsigned(lo)|(unsigned(hi)<<8);
            if((waitTicks%100)==0 || mv>=824)
                printf("[k70-cam-live] wait 0x4a1=%u ticks=%u hal=%d\n",mv,waitTicks,native_camera_hal_stage);
            if(mv==824 || waitTicks>=1100){
                autoTriggered=true;
                __atomic_store_n(&gLiveAuto,1u,__ATOMIC_RELEASE);
                __atomic_store_n(&gLiveWant,1u,__ATOMIC_RELEASE);
                printf("[k70-cam-live] auto-start 30f hal_stage=%d ticks=%u mv=%u\n",native_camera_hal_stage,waitTicks,mv);
            }
        }
        if(__atomic_load_n(&gLiveWant,__ATOMIC_ACQUIRE))break;
        IOSleep(50);
        ++waitTicks;
    }
    if(__atomic_load_n(&gLiveShutdown,__ATOMIC_ACQUIRE)){
        releaseReceivePool();
        showMemory();
        return;
    }
    if(VideoState::read(native_video_stats).cold()){
        for(unsigned w0=0;w0<200 && native_video_stats[0]!=6;w0++)IOSleep(50);
        printf("[k70-cam-live] waking Iris3 autonomously st=%d\n",native_video_stats[0]);
        k70_video_hw_selftest();
    }
    for(;polls<750;polls++){
        IOSleep(20);
        const auto v=VideoState::read(native_video_stats);
        if(!v.stable()){result=-2;break;}
        if(!v.running())continue;
        IOSleep(20);
        if(!VideoState::read(native_video_stats).running() || !isolated() ||
           !padsFree(w) || (rd32(w.pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK)!=supplyN){result=-3;break;}
        SupplyReader port={w};
        result=id.inspect(port,supplyMap[0],supplyN);
        if(!result)result=post.observe(port,id);
        if(!VideoState::read(native_video_stats).running() || !padsFree(w))result=-4;
        break;
    }
#else
    for(;polls<1100;polls++){
        IOSleep(100);
        const auto v=VideoState::read(native_video_stats);
        if(!v.stable()){result=-2;break;}
        if(!v.running())continue;
        IOSleep(20);
        if(!VideoState::read(native_video_stats).running() || !isolated() ||
           !padsFree(w) || (rd32(w.pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK)!=supplyN){result=-3;break;}
        SupplyReader port={w};
        result=id.inspect(port,supplyMap[0],supplyN);
        if(!result)result=post.observe(port,id);
        if(!VideoState::read(native_video_stats).running() || !padsFree(w))result=-4;
        break;
    }
#endif
    const auto v=VideoState::read(native_video_stats);
    printf("[k70-imx-media] rc=%d polls=%u core=%d interrupts=%d found=0x%x id=%u words=%u reads=%u own_votes=0 frames=0\n",
        result,polls,v.core,v.interrupts,v.lookup,id.seen,post.valid,post.reads);
    for(unsigned k=0;k<post.valid;k++){
        const unsigned p=k/Supply::Count,i=k%Supply::Count;
        auto &s=post.log[p][i];
        printf("[k70-imx-post] phase=%u page=0x%x status=0x%x enable=0x%x selector=%u mode=0x%x\n",
            p,Supply::Pages[i],s.raw[0],s.raw[1],s.selector(),s.raw[4]);
    }
#if K70_SUPPLY_STAGE>=5
    if(!result)qualifyWake(w,post);
#if defined(K70_RX_BIND)
    else{
        releaseReceivePool();
        showMemory();
    }
#endif
#endif
}
