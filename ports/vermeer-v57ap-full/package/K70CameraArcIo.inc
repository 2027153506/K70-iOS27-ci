// SPDX-License-Identifier: BSD-2-Clause-Patent
// RSC query with all camera clocks and sensor rails off.
static QcomRpmhResource arcDb[4];
static Receipt arcSamples[2][4];
static int arcResult=-30;
static unsigned arcCount;
static Receipt l8Queries[2][3];
static unsigned l8Count;
static Ldo l8After[2];
#if defined(K70_VIO_CONTROL) && K70_VIO_CONTROL
static Receipt &control=receipt; // also counted by the board's selector_votes
static Ldo settled[2];
static int setSelector(Watch &w,Channel &ch){
    {
        AppsSmmuLock lock;
        Ldo last={};
        if(!lock.ready() || !padsFree(w) || w.sampleLdo(last) ||
            !Arc::controlReady(seen[0],seen[1],last,l8Queries[0],control))return -41;
        const auto at=timeUs();
        control.rc=voltage(ch,seen[0],seen[1],control);
        control.us=unsigned(timeUs()-at);
    }
    for(unsigned j=0;j<2;j++){
        IOSleep(j?8:2);
        if(w.sampleLdo(settled[j]) || !fixedOff(settled[j]))return -42;
    }
    return !control.rc && control.clean && control.issued && padsFree(w)?0:-43;
}
#endif
static void readArc(Watch &w){
    if(!isolated() || !boardReads.verified() || arcCount || !padsFree(w))return;
    Channel ch={w.rsc.va};
    arcDb[0]=w.cx;arcDb[1]=w.mx;arcDb[2]=w.parent;arcDb[3]=w.memory;
    for(unsigned j=0;j<4;j++)if(!Arc::legal(arcDb[j],j)){arcResult=-31-int(j);return;}
    for(unsigned i=0;i<2;i++){
        for(unsigned j=0;j<4;j++){
            auto &s=arcSamples[i][j];
            AppsSmmuLock lock;
            if(!lock.ready()){arcResult=-35;return;}
            uint64_t t=timeUs();
            s.rc=Arc::sample(ch,seen[0],seen[1],j,arcDb[j],s);
            s.us=uint32_t(timeUs()-t);
            ++arcCount;
            if(s.rc || !s.clean){arcResult=s.rc?s.rc:-36;return;}
        }
        {
            AppsSmmuLock lock;
            if(!lock.ready() || !padsFree(w)){arcResult=-38;return;}
            for(unsigned j=0;j<3;j++){
                auto &s=l8Queries[i][j];
                const uint64_t t=timeUs();
                s.rc=Arc::readVio(ch,seen[0],seen[1],j,w.vio,s);
                s.us=unsigned(timeUs()-t);
                ++l8Count;
                if(s.rc || !s.clean || !s.issued){arcResult=-39;return;}
            }
            auto &v=l8After[i];
            unsigned expected=seen[1].vio.mv();
#if defined(K70_VIO_CONTROL) && K70_VIO_CONTROL
            if(i)expected=VioMv;
#endif
            if(w.sampleLdo(v) || !offKnown(v) || v.mv()!=expected){
                arcResult=-40;return;
            }
        }
#if defined(K70_VIO_CONTROL) && K70_VIO_CONTROL
        if(!i){
            arcResult=setSelector(w,ch);
            if(arcResult)return;
        }
#endif
        if(!i)IODelay(1000);
    }
    arcResult=padsFree(w)?0:-37;
}
static void showArc(){
#if defined(K70_VIO_CONTROL) && K70_VIO_CONTROL
    printf("[k70-imx-arc] rc=%d n=%u msg=0x%x write_requests=%u frames=0\n",arcResult,arcCount,Arc::ReadMessage,control.issued);
    printf("[k70-imx-control] addr=0x%x target=%u rc=%d issued=%u stat=%u cmd=0x%x irq=0x%x clean=%u us=%u off=%u,%u mv=%u,%u\n",
           VioAddress,VioMv,control.rc,control.issued,control.status,control.cmd,control.irq,control.clean,control.us,
           fixedOff(settled[0]),fixedOff(settled[1]),settled[0].mv(),settled[1].mv());
#else
    printf("[k70-imx-arc] rc=%d n=%u msg=0x%x write_requests=0 frames=0\n",arcResult,arcCount,Arc::ReadMessage);
#endif
    for(unsigned j=0;j<l8Count;j++){
        const auto &s=l8Queries[j/3][j%3];const auto &v=l8After[j/3];
        printf("[k70-imx-feedback] p=%u i=%u addr=0x%x rc=%d issued=%u cmd=0x%x irq=0x%x resp=0x%x us=%u clean=%u spmi=%u,%u,%u status=0x%x\n",
            j/3,j%3,VioAddress+(j%3)*4,s.rc,s.issued,s.cmd,s.irq,s.answer,s.us,s.clean,v.mv(),v.enable,v.mode,v.status);
    }
    for(unsigned j=0;j<4;j++){
        const auto &v=arcDb[j];const auto *p=v.levels;
        printf("[k70-imx-levels] i=%u addr=0x%x n=%u entries=%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u\n",
            j,v.address,v.level_count,p[0],p[1],p[2],p[3],p[4],p[5],p[6],p[7],p[8],p[9],p[10],p[11],p[12],p[13],p[14],p[15]);
    }
    for(unsigned j=0;j<arcCount;j++){
        const auto &s=arcSamples[j/4][j%4];
        printf("[k70-imx-query] p=%u i=%u rc=%d issued=%u before=0x%x irq=0x%x stat=%u cmd=0x%x resp=0x%x ctrl=0x%x clean=%u us=%u\n",
            j/4,j%4,s.rc,s.issued,s.before,s.irq,s.status,s.cmd,s.answer,s.ctrl,s.clean,s.us);
    }
}
