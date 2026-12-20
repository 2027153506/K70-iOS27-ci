// SPDX-License-Identifier: BSD-2-Clause-Patent
// Active DRV2 vote only. No VIO, physical PMIC selector or sensor writes.
static Arc::Summary corner;
static unsigned cornerTxn;
static Receipt observations[32];
static unsigned indices[32];
struct CornerIo {
    Watch &w;
    AppsSmmuLock &guard;
    Channel ch;
    CornerIo(Watch &v,AppsSmmuLock &g):w(v),guard(g),ch{v.rsc.va}{}
    bool exclusive()const{
#if K70_IMX_TEST==21
        if(native_video_stats[14])return false;
#endif
        return guard.ready() && w.rsc.va && !receipt.issued;
    }
    bool parked()const{
        if(!exclusive() || !padsFree(w))return false;
        for(unsigned i=0;i<6;i++)if(rd32(w.gcc.va,Gates[i])!=seen[1].gcc[i])return false;
        return true;
    }
    const QcomRpmhResource &table(unsigned i)const{
        return i==0?w.cx:i==1?w.mx:i==2?w.parent:w.memory;
    }
    bool observe(unsigned i,unsigned &answer){
        if(i>=4 || !exclusive() || cornerTxn>=32)return false;
        indices[cornerTxn]=i;
        auto &s=observations[cornerTxn++];
        uint64_t t=timeUs();
        s.rc=Arc::sample(ch,seen[0],seen[1],i,table(i),s);
        s.us=unsigned(timeUs()-t);answer=s.answer;
        return !s.rc && s.issued && s.clean && (s.irq&4) && s.cmd==0x10101;
    }
    bool place(unsigned i,Arc::Line &x,bool release){
        if(i!=Arc::Mxc || !parked() || table(i).address!=0x300a0 || x.previous ||
           x.requested!=4 || table(i).levels[4]!=192)return false;
        const uint64_t t=timeUs();
        bool ok=Arc::update(ch,seen[0],seen[1],i,table(i),x,release);
        (release?x.drop:x.vote).us=unsigned(timeUs()-t);
        return ok;
    }
};
static bool knownTable(const QcomRpmhResource &v,unsigned i){
    constexpr uint16_t minor[]={0,64,128,192,256,384};
    constexpr uint16_t others[]={0,16,64,128,192,256,320,384,416,480};
    if(!Arc::legal(v,i) || v.level_count!=(i?10:6))return false;
    for(unsigned j=0;j<v.level_count;j++)if(v.levels[j]!=(i?others[j]:minor[j]))return false;
    return true;
}
static int checkBaseline(CornerIo &io){
    if(!io.parked() || !isolated() || !boardReads.verified() || cornerTxn)return -1;
    for(unsigned i=0;i<4;i++){
        const auto &v=io.table(i);unsigned x=0,y=0;
        if(!knownTable(v,i))return -2;
        if(!io.observe(i,x) || !io.observe(i,y))return -3;
        if(x || y)return -4;
    }
    return 0;
}
#if K70_IMX_TEST==21
#include "K70CameraPllIo.inc"
#endif
static void mxcTest(Watch &w){
    corner.rc=-20;corner.close=-20;
    AppsSmmuLock lock;
    CornerIo io(w,lock);
    if((corner.rc=checkBaseline(io))!=0)return;
    auto &s=corner.line[Arc::Mxc];
    if(!Arc::pick(w.mx,Arc::Mxc,0,s)){corner.rc=-5;return;}
    s.reads=2;
    Arc::ClockLease<CornerIo> lease={io,corner};
    corner.step=1;
    corner.rc=lease.change(Arc::Mxc)?0:-6;
    if(!corner.rc){
        corner.step=2;
        IODelay(100);
        unsigned again=0;
        if(!lease.inspect(Arc::Mxc,again) || again!=s.requested)corner.rc=-7;
        else corner.ready=true;
    }
#if K70_IMX_TEST==21
    if(!corner.rc && corner.ready){
        corner.step=3;
        if(!sourceTest(io)){corner.close=-12;corner.stranded=2;return;}
        if(pllLog.rc || clocks.rc)corner.rc=-13;
    }
#endif
    // If the command posted but no vote can be observed, the request
    // cannot be called a success, even if later readbacks are zero.
    corner.close=lease.undo(Arc::Mxc)?0:-8;
    if(s.changed)corner.stranded=2;
    if(!corner.close && s.vote.issued && !s.drop.issued)corner.close=-9;
    if(corner.close)return;
    for(unsigned i=0;i<4;i++){
        unsigned v=0;
        if(!io.observe(i,v) || v){corner.close=-10;return;}
    }
    corner.released=io.parked();
    if(!corner.released)corner.close=-11;
}
static void showCorner(){
    auto &s=corner;
    printf("[k70-imx-corner] rc=%d close=%d step=%u ready=%u released=%u reads=%u kept=%u frames=0\n",
        s.rc,s.close,s.step,s.ready,s.released,cornerTxn,s.stranded);
    for(unsigned i=0;i<4;i++){
        const auto &x=s.line[i];const auto &a=x.vote;const auto &b=x.drop;
        if(!x.reads)continue;
        printf("[k70-imx-floor] i=%u initial=%u selected=%u end=%u writes=%u held=%u restored=%u take=%u,%d,0x%x,0x%x,%u,%u give=%u,%d,0x%x,0x%x,%u,%u\n",
            i,x.previous,x.requested,x.end,x.writes,x.changed,x.restored,a.issued,a.rc,a.irq,a.cmd,a.clean,a.us,
            b.issued,b.rc,b.irq,b.cmd,b.clean,b.us);
    }
    for(unsigned j=0;j<cornerTxn;j++){
        const auto &q=observations[j];
        printf("[k70-imx-floorread] n=%u i=%u rc=%d irq=0x%x cmd=0x%x resp=0x%x clean=%u us=%u\n",
            j,indices[j],q.rc,q.irq,q.cmd,q.answer,q.clean,q.us);
    }
}
