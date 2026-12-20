// SPDX-License-Identifier: BSD-2-Clause-Patent
// Active-only camera clock supply lease. APPS owns only changes made
// here to MXC and MMCX. CX and MX are never programmed by this client.
#pragma once
#include "K70CameraArc.h"
namespace K70Slot2 {
namespace Arc {
constexpr unsigned Mm=0,Mxc=1,Cx=2,Mx=3;
constexpr unsigned minLevel[]={64,192,64,64};
struct Line {
    unsigned previous,requested,minimum,seen,end,reads,writes;
    bool changed,restored;
    Receipt vote,drop;
};
struct Summary {
    Line line[4];
    unsigned step,stranded;
    int rc,close;
    bool ready,released;
};
inline bool pick(const QcomRpmhResource &r,unsigned i,unsigned old,Line &slot){
    if(!legal(r,i) || old>=r.level_count || slot.reads || slot.writes || slot.changed)return false;
    unsigned index=0;
    while(index<r.level_count && r.levels[index]<minLevel[i])++index;
    if(index>=r.level_count || (i<2 && r.levels[index]>256))return false;
    if(i>=2 && old<index)return false;
    slot.previous=old;slot.requested=old>index?old:index;slot.minimum=index;
    return true;
}
template<class Io>
bool update(Io &io,const Survey &a,const Survey &b,unsigned i,const QcomRpmhResource &r,Line &line,bool restore){
    Line fresh={};
    if(i>=2 || !pick(r,i,line.previous,fresh) || line.requested!=fresh.requested ||
       line.minimum!=fresh.minimum || line.previous>=line.requested || line.reads<3 ||
       line.seen!=(restore?line.requested:line.previous))return false;
    if(restore?(!line.changed || !line.vote.issued || line.drop.issued || line.writes!=1):
        (line.changed || line.vote.issued || line.writes || line.drop.issued))return false;
    auto &v=restore?line.drop:line.vote;
    v.rc=Detail::transaction<true>(io,a,b,i,r,v,restore?line.previous:line.requested);
    return !v.rc && v.issued && v.clean;
}
template<class Board> struct ClockLease {
    Board &io;Summary &s;
    bool inspect(unsigned i,unsigned &v){
        if(i>=4 || !io.exclusive() || !io.observe(i,v) || v>=io.table(i).level_count)return false;
        s.line[i].seen=v;++s.line[i].reads;return true;
    }
    bool change(unsigned i){
        if(i>=2)return false;
        auto &x=s.line[i];unsigned before=0;
        if(!inspect(i,before) || before!=x.previous || x.changed)return false;
        if(before==x.requested)return true;
        if(before>x.requested || x.requested!=x.minimum || !io.exclusive())return false;
        const bool accepted=io.place(i,x,false);
        if(x.vote.issued){x.changed=true;++x.writes;}
        return accepted && x.changed && !x.vote.rc && x.vote.clean && inspect(i,before) && before==x.requested;
    }
    bool check(){
        if(!s.ready || !io.exclusive())return false;
        for(unsigned i=0;i<4;i++){
            unsigned result=0;
            if(!inspect(i,result) || result!=s.line[i].requested || result<s.line[i].minimum)return false;
        }
        return true;
    }
    int start(){
        if(s.step || s.ready || s.released || !io.exclusive() || !io.parked())return -1;
        s.step=1;
        for(unsigned i=0;i<4;i++){
            unsigned a=0,b=0;
            if(!io.observe(i,a) || !io.observe(i,b) || a!=b || !pick(io.table(i),i,a,s.line[i]))return -2-int(i);
            s.line[i].reads=2;s.line[i].seen=a;
        }
        s.step=2;
        if(!change(Mxc))return -6;
        s.step=3;
        if(!change(Mm))return -7;
        s.step=4;s.ready=true;
        if(!check()){s.ready=false;return -8;}
        s.step=5;return 0;
    }
    bool undo(unsigned i){
        if(i>=2)return false;
        auto &x=s.line[i];
        if(!x.changed)return true;
        unsigned v=0;
        if(!io.parked() || !inspect(i,v))return false;
        if(v==x.requested){
            if(!x.vote.issued || x.drop.issued || !io.exclusive())return false;
            bool ok=io.place(i,x,true);
            if(x.drop.issued)++x.writes;
            if(!ok || !x.drop.issued || x.drop.rc || !x.drop.clean ||
               !inspect(i,v) || v!=x.previous)return false;
        }else{
            // The vote was posted. A read of the original setting is
            // ambiguous until we have actually issued the inverse.
            // Do not label an unobservable request restored.
            return false;
        }
        x.end=v;x.restored=true;x.changed=false;return true;
    }
    int stop(){
        s.ready=false;
        if(!io.parked() || !io.exclusive()){s.stranded=unsigned(s.line[Mm].changed)+2u*s.line[Mxc].changed;return -9;}
        if(!undo(Mm) || !undo(Mxc)){
            s.stranded=unsigned(s.line[Mm].changed)+2u*s.line[Mxc].changed;
            return -10;
        }
        if(s.step<2)return -11;
        for(unsigned i=0;i<4;i++){
            auto &q=s.line[i];
            if(!inspect(i,q.end) || q.end!=q.previous)return -12;
        }
        s.released=true;return 0;
    }
};
}
}
