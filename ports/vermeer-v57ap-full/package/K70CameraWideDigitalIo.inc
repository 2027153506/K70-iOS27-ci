// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fixed APID observation. An EE4 resource is always read through the
// observer window. Only the exact L1C vote has a DRV write path.
static WideDigital::Log wideDig;
static bool wideBaseline(Watch &w){
    if(!w.wideTable || !isolated() || portStatus || !boardReads.verified() ||
       !noChange(seen[0],seen[1]) || !idle(seen[0]) || !idle(seen[1]))return false;
    for(auto &p:otherRail)if(!WideDigital::qualified(p[0],p[1]))return false;
    if(otherRail[0][0].ldo.mv()!=otherRail[1][0].ldo.mv())return false;
    for(auto &r:boardReads.value)if(r[0]!=ResetEn || r[6]!=DefaultAna ||
        r[7]!=DefaultAna || r[8]!=ResetEn)return false;
    return true;
}
static bool wideSample(Watch &w,bool active){
    auto &d=wideDig;
    if(d.count>=10)return false;
    Ldo custom={};
    auto &v=d.sample[d.count++];
    return !w.readLdo(v,WideDigital::Apid) &&
        (active?WideDigital::poweredOn(v):WideDigital::poweredOff(v,true)) &&
        !w.readLdo(custom,WideDigital::SharedApid) && WideDigital::sharedIdle(custom);
}
struct WideChannel:Channel {
    Watch &w;
    WideChannel(Watch &v):Channel{v.rsc.va},w(v){}
    bool readyDigital(RailAction action){
        auto &d=wideDig;
        if(!w.wideTable || !w.rsc.va || !w.obs.va || portStatus)return false;
        // After a possibly issued enable, always try to drop our own
        // vote even when independent readiness verification failed.
        if(action==RailAction::Disable)return d.owned && d.vote[1].issued && !d.vote[2].issued;
        if(d.owned || d.vote[1].issued || !wideBaseline(w))return false;
        Ldo v={},c={},b={};
        if(w.readLdo(v,WideDigital::Apid) || w.readLdo(c,WideDigital::SharedApid) ||
           !WideDigital::sharedIdle(c) || w.sampleLdo(b))return false;
        if(action==RailAction::SetWhileOff)
            return !d.step && !d.vote[0].issued && offKnown(b) && b.mv()==seen[1].vio.mv() &&
                WideDigital::poweredOff(v,false) && v.mv()==otherRail[1][0].ldo.mv();
        return action==RailAction::Enable && d.valid && d.step==1 &&
            fixedOn(b) && WideDigital::poweredOff(v,true);
    }
};
static bool wideCommand(Watch &w,unsigned slot,RailAction op){
    if(slot>=3 || slot!=unsigned(op))return false;
    WideChannel ch(w);
    auto &r=wideDig.vote[slot];
    if(r.issued)return false;
    AppsSmmuLock l;
    if(!l.ready())return false;
    auto now=timeUs();
    r.rc=request<true>(ch,seen[0],seen[1],r,op);
    r.us=uint32_t(timeUs()-now);
    if(op==RailAction::Enable && r.issued)wideDig.owned=true;
    const bool ok=!r.rc && r.issued && r.clean;
    if(ok && op==RailAction::Disable)wideDig.owned=false;
    return ok;
}
static bool prepareWideDigital(Watch &w){
    auto &d=wideDig;
    d.rc=-1;
    if(d.step || !wideBaseline(w) || !padsFree(w))return false;
    d.rc=-2;
    if(!wideCommand(w,0,RailAction::SetWhileOff))return false;
    d.step=1;
    for(unsigned j=0;j<2;j++){
        IOSleep(j?8:2);Ldo io={};
        d.rc=-3-int(j);
        if(!wideSample(w,false) || w.sampleLdo(io) || !offKnown(io) ||
            io.mv()!=seen[1].vio.mv() || !padsFree(w))return false;
    }
    d.rc=0;d.valid=true;
    return true;
}
static void showWideDigital(){
    const auto &d=wideDig;
    printf("[k70-imx-dig] select=%u rc=%d prepared=%u step=%u owned=%u count=%u\n",
        unsigned(K70_WIDE_SELECT),d.rc,d.valid,d.step,d.owned,d.count);
    for(unsigned i=0;i<3;i++){
        const auto &v=d.vote[i];
        printf("[k70-imx-digcmd] op=%u issued=%u rc=%d clean=%u cmd=0x%x irq=0x%x us=%u\n",
            i,v.issued,v.rc,v.clean,v.cmd,v.irq,v.us);
    }
    for(unsigned i=0;i<d.count;i++){
        const auto &v=d.sample[i];
        printf("[k70-imx-digstate] n=%u type=0x%x sub=0x%x status=0x%x en=0x%x mode=%u mv=%u\n",
            i,v.type,v.subtype,v.status,v.enable,v.mode,v.mv());
    }
}
