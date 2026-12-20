// SPDX-License-Identifier: BSD-2-Clause-Patent
// Observation only. Never signal a fence, reschedule a swap or clear hardware.
// Store no touches, pixels, surface identifiers or object addresses in rows.
// The nearest previous HID report is temporal context, not causal attribution.
#pragma once
#include <stdint.h>
namespace K70Panel {
enum Step:unsigned {Accept,Prepare,RetryFence,GpuDone,DeferTx,Command,Submit,Busy,Done,Timeout,Retire,Other};
constexpr unsigned Capacity=4096,Incomplete=1,Unknown=2,Replaced=4,Lost=8;
struct Row {
    uint64_t validated,priorHid,work,gpu,idle,submitted,low,high;
    uint32_t number,flags,tries,defers,readStart,writeStart,readEnd,writeEnd;
    bool bracket()const{
        return !flags && number && validated && validated<=work && work<=gpu && gpu<=idle &&
            idle<=submitted && submitted<=high && idle<=low && low<=high && high;
    }
};
struct Key {uintptr_t key;unsigned seq;};
struct Header {
    unsigned epoch,accepted,other,done,expired,replaced,overflow,dropped,missing,unmapped;
    unsigned polls,observed,confirmed,contradictions;
    uint64_t first,last;
};
// Bound passive observation even if the driver stops, the work loop stalls,
// or the PP bit never arrives. Each poll runs on its own event source.
struct Follow {
    uint64_t key,stamp,origin;
    unsigned attempts;
    void arm(uint64_t k,uint64_t tag,uint64_t us){
        *this={};
        if(k && tag && us){key=k;stamp=tag;origin=us;}
    }
    bool live(uint64_t k,uint64_t tag,uint64_t us)const{
        return key && key==k && tag==stamp && us>=origin && us-origin<35000 && attempts<48;
    }
    unsigned next(uint64_t k,uint64_t tag,uint64_t us){
        if(!live(k,tag,us)){*this={};return 0;}
        ++attempts;
        const auto delta=us-origin;
        return attempts==1?3000u:delta<18000?500u:1200u;
    }
};
struct Store {
    Row *rows;
    unsigned capacity;
    Header window;
    Key keys[8];
    unsigned outstanding,early;
    bool recording;
    bool start(unsigned epoch,uint64_t t){
        if(!rows || !capacity || capacity>Capacity || !epoch || epoch<=window.epoch || !t)return false;
        recording=false;window={};window.epoch=epoch;window.first=t;
        for(auto &key:keys)key={};
        outstanding=early=0;recording=true;return true;
    }
    Row *get(unsigned seq){
        if(!seq || seq>window.accepted || window.accepted-seq>=capacity)return nullptr;
        Row &r=rows[(seq-1)%capacity];
        return r.number==seq?&r:nullptr;
    }
    Key *find(uintptr_t k){
        if(k)for(auto &x:keys)if(x.key==k)return &x;
        return nullptr;
    }
    void miss(){
        if(auto r=get(outstanding))r->flags|=Incomplete;
        if(outstanding)++window.missing;
        outstanding=0;
    }
    uint64_t ticket()const{
        return recording && outstanding?(uint64_t(window.epoch)<<32)|outstanding:0;
    }
    void monitor(uint64_t id,bool pending,bool complete,uint64_t low,uint64_t high,uint32_t rd,uint32_t wr){
        if(!id || id!=ticket())return;
        Row *r=get(outstanding);
        if(!r || (pending && complete) || low<r->submitted || high<low || low<window.last){
            ++window.dropped;miss();return;
        }
        ++window.polls;
        // A pending flush with all PP bits present does not prove PP is busy.
        if(pending)event(Busy,0,low);
        if(!complete)return;
        const unsigned seq=outstanding;
        event(Done,0,high,0,rd,wr);
        if(!outstanding && r->high==high){early=seq;++window.observed;}
    }
    void event(Step op,uintptr_t key,uint64_t t,uint64_t hid=0,uint32_t rd=0,uint32_t wr=0){
        if(!recording)return;
        if(t<window.first || t<window.last){
            ++window.dropped;recording=false;miss();return;
        }
        window.last=t;
        if(op==Other){miss();++window.other;return;}
        if(op==Busy || op==Done || op==Timeout){
            if(early && !outstanding){
                if(op==Done)++window.confirmed;
                else{
                    if(auto prior=get(early))prior->flags|=Unknown;
                    ++window.contradictions;
                    ++window.dropped;
                }
                if(op!=Busy)early=0;
                return;
            }
            Row *r=get(outstanding);
            if(!r){if(op!=Busy)++window.unmapped;return;}
            if(op==Busy){
                if(t>=r->submitted && t>=r->low)r->low=t;
                return;
            }
            outstanding=0;
            if(op==Timeout){r->flags|=Lost;++window.expired;return;}
            r->high=t;r->readEnd=rd;r->writeEnd=wr;
            ++window.done;return;
        }
        auto hit=find(key);
        if(op==Accept){
            if(!key || window.accepted==~0u){++window.dropped;recording=false;miss();return;}
            if(hit){
                if(auto prev=get(hit->seq))prev->flags|=Replaced;
                ++window.replaced;*hit={};
            }
            if(window.accepted>=capacity)++window.overflow;
            const auto n=++window.accepted;
            auto &v=rows[(n-1)%capacity];
            v={};v.number=n;v.validated=t;v.priorHid=(hid && hid<=t)?hid:0;
            for(auto &k:keys)if(!k.key){k={key,n};return;}
            ++window.dropped;v.flags|=Unknown;return;
        }
        if(op==Retire){if(hit)*hit={};return;}
        if(op==Submit){miss();early=0;}
        auto r=hit?get(hit->seq):nullptr;
        if(!r){++window.unmapped;return;}
        if(r->submitted){r->flags|=Replaced;++window.replaced;return;}
        switch(op){
        case Prepare:if(!r->work)r->work=t;break;
        case RetryFence:++r->tries;break;
        case GpuDone:if(!r->gpu)r->gpu=t;break;
        case DeferTx:++r->defers;break;
        case Command:r->idle=t;break;
        case Submit:
            // Command is sampled before the CTL store. The post-submit
            // clock read alone is not a lower bound on hardware completion.
            r->submitted=t;r->low=r->idle;r->readStart=rd;r->writeStart=wr;
            outstanding=r->number;
            if(!r->gpu || !r->work || !r->idle)r->flags|=Unknown;
            break;
        default:r->flags|=Unknown;break;
        }
    }
    void freeze(){
        if(recording)miss();
        recording=false;
        for(auto &key:keys)key={};
    }
};
}
