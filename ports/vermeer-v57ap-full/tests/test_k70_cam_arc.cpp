// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host protocol checks. These are not hardware samples.
#include "K70CameraCorner.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Query {
    static constexpr unsigned base=672*Tcs;
    unsigned issued=0,calls=0,delays=0,reg[650]={},index=0,fault=0;
    bool setting=false,selector=false;
    unsigned expect=0;
    Query(){
        reg[0]=7;reg[1]=1;reg[(base+0x28)/4]=1;
        reg[(base+0x34)/4]=0x10108;reg[(base+0x38)/4]=0x41400;
        reg[(base+0x3c)/4]=1800;reg[(base+0x20)/4]=5;
    }
    unsigned read(unsigned n){
        assert(!(n&3) && n<sizeof reg);return reg[n/4];
    }
    void write(unsigned n,unsigned value){
        if(!setting)assert(n!=base+0x3c);
        ++calls;
        if(n==8){assert(value==4);reg[1]&=~value;return;}
        assert(n>=base && n<=base+0x3c && n!=base+0x28);
        if(fault==1 && n==base+0x34 && value==0x108)return;
        if(n==base+0x24 && value&0x1000000){
            assert(value==0x1010000 && bool(read(base+0x34)&(1u<<16))==setting);
            assert(read(base+0x34)==(setting?0x10108:0x108) && read(base+0x38)==(selector?0x41400+4*index:Arc::ids[index]));
            assert(read(base+0x3c)==(setting?expect:1800u) && read(base+0x20)==1 && read(base+0x2c)==1);
            assert(read(base+0x24)==0x10000 && !issued);
            ++issued;
            if(fault!=2)reg[1]|=4;
            if(fault!=3)reg[(base+0x40)/4]=0x10100;
            if(fault==4)reg[(base+0x28)/4]=0;
            reg[(base+0x44)/4]=fault==5?3:1;
        }
        reg[n/4]=value;
    }
    void delay(){++delays;}
    void restored(){
        assert(reg[1]==1 && !read(base+0x24) && !read(base+0x2c));
        assert(read(base+0x20)==5 && read(base+0x34)==0x10108 && read(base+0x38)==0x41400 && read(base+0x3c)==1800);
    }
};
int main(){
    Survey s={};
    for(auto &p:s.pin)p={1,0,0xe2};
    for(auto &g:s.gcc)g=0x80000000;
    s.ldob8=0x41400;s.apid=686;s.cx=0x30080;s.mx=0x300a0;s.rsc=0x30000;
    s.ie=7;s.status=1;s.vio={4,0x91,3,0,0x90,11,7};
    {
        Receipt sel={},q[3]={};
        for(auto &v:q){v.status=v.clean=v.issued=1;v.irq=TcsMask;v.cmd=0x10101;}
        assert(Arc::controlReady(s,s,s.vio,q,sel));
        for(auto &v:q){
            unsigned *flags[]={&v.status,&v.clean,&v.issued,&v.irq,&v.cmd,&v.answer};
            for(auto f:flags){
                unsigned save=*f;*f=save?0:1;
                assert(!Arc::controlReady(s,s,s.vio,q,sel));*f=save;
            }
            v.rc=-1;assert(!Arc::controlReady(s,s,s.vio,q,sel));v.rc=0;
        }
        auto on=s.vio;on.enable=0x80;
        assert(!Arc::controlReady(s,s,on,q,sel));
        sel.issued=1;assert(!Arc::controlReady(s,s,s.vio,q,sel));
    }
    for(unsigned i=0;i<6;i++){
        Query q;q.index=i;q.selector=true;Receipt result={};
        QcomRpmhResource v={};v.address=0x41400;
        assert(!Arc::readVio(q,s,s,i,v,result)==(i<3));
        assert(q.issued==unsigned(i<3));q.restored();
        for(unsigned k=0;k<32;k++){
            auto wrong=v;wrong.address^=1u<<k;
            Receipt failed={};Query no;
            assert(Arc::readVio(no,s,s,i,wrong,failed)<0 && !no.calls);
        }
    }
    for(unsigned i=0;i<4;i++){
        QcomRpmhResource v={Arc::ids[i],{0,16,48},3};
        for(unsigned n=0;n<6;n++){
            Query q;q.index=i;q.fault=n;Receipt o={};
            int rc=Arc::sample(q,s,s,i,v,o);
            assert((rc==0)==(!n));
            if(n==4){assert(!o.clean && q.delays==1000);continue;}
            q.restored();
            assert(o.clean && q.issued==(n==1?0u:1u));
            const unsigned saved=q.calls;
            assert(Arc::sample(q,s,s,i,v,o) && saved==q.calls);
        }
        for(unsigned bit=0;bit<32;bit++){
            auto bad=v;bad.address^=1u<<bit;
            Query q;Receipt o={};
            assert(Arc::sample(q,s,s,i,bad,o) && !q.calls);
            auto other=s;other.rsc^=1u<<bit;
            assert(Arc::sample(q,other,s,i,v,o) && !q.calls);
        }
        for(unsigned j=0;j<4;j++){
            Query q;Receipt o={};
            if(!j)q.reg[1]|=4;
            if(j==1)q.reg[(q.base+0x24)/4]=1;
            if(j==2)q.reg[(q.base+0x2c)/4]=1;
            if(j==3)q.reg[(q.base+0x28)/4]=0;
            assert(Arc::sample(q,s,s,i,v,o) && !q.calls);
        }
    }
    for(unsigned i=0;i<4;i++){
        QcomRpmhResource v={Arc::ids[i],{0,16,48,64,128,192,256,384},8};
        for(unsigned n=0;n<8;n++){
            Arc::Line x={};bool allowed=Arc::pick(v,i,n,x);
            x.seen=n;x.reads=3;
            Query q;q.index=i;q.setting=true;q.expect=i==0?3:5;
            assert(!Arc::update(q,s,s,i,v,x,true) && !q.calls);
            Arc::Line bad=x;bad.requested=7;
            assert(!Arc::update(q,s,s,i,v,bad,false) && !q.calls);
            if(!allowed || i>=2 || n>=q.expect){
                assert(!Arc::update(q,s,s,i,v,x,false) && !q.calls);continue;
            }
            assert(Arc::update(q,s,s,i,v,x,false) && q.issued==1);
            q.restored();
            x.writes=1;x.changed=true;x.seen=q.expect;
            Query r;r.index=i;r.setting=true;r.expect=n;
            assert(!Arc::update(r,s,s,i,v,x,false) && !r.calls);
            assert(Arc::update(r,s,s,i,v,x,true) && r.issued==1);
            r.restored();
            assert(!Arc::update(r,s,s,i,v,x,true) && r.issued==1);
        }
    }
    puts("host ARC: four read-only queries, votes limited to two owned floors, no lowering existing settings and rollback");
}
