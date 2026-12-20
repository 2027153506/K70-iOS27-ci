// SPDX-License-Identifier: BSD-2-Clause-Patent
// The existing Iris owner requests MXC NOM, MMCX NOM and MM1 enable
// once per boot. Do not add a new camera vote or lower a shared rail.
// This file checks the completion of those exact three requests.
#pragma once
#include "QcomRpmh.h"
namespace K70VideoVote {
constexpr unsigned Slot=2,Bit=1u<<Slot,Level=256,Enable=0x60000001;
struct Set {
    unsigned mx,mm,mm1;
    bool bind(const QcomRpmhResource &mxc,const QcomRpmhResource &mmcx,const QcomRpmhResource &bus) {
        // The selector helper clamps to the largest available entry.
        // Reject clamped, incomplete or reordered tables.
        if(mx || mm || mm1 || mxc.address!=0x300a0 || mmcx.address!=0x30080 ||
           (bus.address>>16)!=5 || (bus.address&3) || mxc.level_count!=10 || mmcx.level_count!=6)return false;
        constexpr unsigned a[]={0,16,64,128,192,256,320,384,416,480};
        constexpr unsigned b[]={0,64,128,192,256,384};
        for(unsigned i=0;i<10;i++)if(mxc.levels[i]!=a[i])return false;
        for(unsigned i=0;i<6;i++)if(mmcx.levels[i]!=b[i])return false;
        unsigned i=0,j=0;
        if(qcom_rpmh_level_index(&mxc,Level,&i) || qcom_rpmh_level_index(&mmcx,Level,&j) ||
           i!=5 || j!=4 || mxc.levels[i]!=Level || mmcx.levels[j]!=Level)return false;
        mx=i;mm=j;mm1=bus.address;
        return true;
    }
};
struct Item {
    unsigned address,value,issued,irq,status,command,polls,clean;
    int rc;
};
struct Log {
    Item item[3];unsigned visited,complete;
    bool ok()const{
        if(visited!=3 || complete!=7)return false;
        for(const auto &q:item)
            if(q.rc || !q.issued || !q.clean || !(q.irq&Bit) || q.status!=1 || q.command!=0x10101)return false;
        return item[0].address==0x300a0 && item[0].value==5 && item[1].address==0x30080 && item[1].value==4 &&
            (item[2].address>>16)==5 && !(item[2].address&3) && item[2].value==Enable;
    }
};
template<class Port> struct Owner {
    Port &io;Log &log;
    bool run(const Set &set) {
        if(log.visited || log.complete || !io.held() || io.version()!=0x30000 || set.mx!=5 || set.mm!=4 ||
           (set.mm1>>16)!=5 || (set.mm1&3))return false;
        auto layout=qcom_rsc_layout(0x30000);
        if(layout.tcs_stride!=672 || layout.cmd_stride!=24 || layout.cmd_data!=0x3c)return false;
        const unsigned addr[]={0x300a0,0x30080,set.mm1},codes[]={set.mx,set.mm,Enable};
        for(unsigned i=0;i<3;i++){
            Item &q=log.item[i];q.address=addr[i];q.value=codes[i];++log.visited;
            q.rc=request(layout,q);
            if(q.rc || !q.clean)return false;
            log.complete|=1u<<i;
        }
        return log.ok();
    }
private:
    int request(const QcomRscLayout &l,Item &q) {
        const unsigned base=Slot*l.tcs_stride,c=base+l.control,e=base+l.cmd_enable;
        const unsigned keep[]={base+l.cmd_msgid,base+l.cmd_addr,base+l.cmd_data,base+l.wait_for_cmpl};
        if(!io.held() || !(io.read(0)&Bit) || (io.read(l.irq_status)&Bit) || io.read(c) || io.read(e) ||
           io.read(base+l.status)!=1)return -1;
        unsigned saved[4]={};
        for(unsigned j=0;j<4;j++)saved[j]=io.read(keep[j]);
        QcomRpmhWrite plan[9]={};
        if(qcom_rpmh_active_request(&l,Slot,&q.address,&q.value,1,plan,9)!=9 ||
           plan[2].value!=0x10108 || plan[3].value!=q.address || plan[4].value!=q.value ||
           plan[8].offset!=c || plan[8].value!=0x1010000)return -2;
        int rc=0;
        // Already idle. Never clear a stale interrupt belonging to another client.
        for(unsigned j=2;j<8;j++){
            io.write(plan[j].offset,plan[j].value);
            if(io.read(plan[j].offset)!=plan[j].value){rc=-3;break;}
        }
        if(!rc && (io.read(l.irq_status)&Bit || io.read(base+l.status)!=1 || !io.held()))rc=-4;
        if(!rc){
            q.issued=1;io.write(c,plan[8].value);
            io.settle();
            for(unsigned j=0;j<800;j++){
                q.irq=io.read(l.irq_status);q.status=io.read(base+l.status);++q.polls;
                if((q.irq&Bit) && q.status==1)break;
                io.pause();
            }
            q.command=io.read(base+0x40);
            if(!(q.irq&Bit) || q.status!=1)rc=-5;
            else if(q.command!=0x10101)rc=-6;
        }
        if(!io.held() || io.read(base+l.status)!=1)return -7;
        io.write(c,io.read(c)&~(1u<<24));
        if(io.read(c)&(1u<<24))return -8;
        io.write(c,0);
        if(io.read(c))return -9;
        io.write(e,0);
        if(io.read(e))return -10;
        if(q.issued && (io.read(l.irq_status)&Bit))io.write(l.irq_clear,Bit);
        for(unsigned j=0;j<4;j++)io.write(keep[j],saved[j]);
        for(unsigned j=0;j<4;j++)if(io.read(keep[j])!=saved[j])return -11;
        if((io.read(l.irq_status)&Bit) || io.read(base+l.status)!=1)return -12;
        q.clean=1;
        return rc;
    }
};
}
