// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer front RST4 only. The two FDTs select qcom,apps in the
// active state and qcom,remote / output-low when suspended.
#pragma once
#include "K70Imx355Survey.h"
namespace K70Slot2 {
struct FrontReset {
    static constexpr unsigned Idle=0x801,Claimed=0x1801,Output=0x1a00,PullDown=0x1a01;
    unsigned before,take,driven,releasing,after,priorOut,down,finalOut;
    unsigned step;
    bool held,released;
    int rc,close;
    template<class IO> static bool readLow(IO &io,unsigned ctl){
        return io.read(0)==ctl && !io.read(4) && io.read(8)==0xe2;
    }
    template<class IO> bool start(IO &io,Pin first,Pin second){
        if(step || held || released || !standbyFront(first,3) || !standbyFront(second,3))return false;
        before=io.read(0);priorOut=io.read(4);
        if(before!=Idle || priorOut || !readLow(io,Idle))return false;
        // Keep the pin as input with a pull-down until the ownership
        // readback is complete. No high drive in this transition.
        step=1;held=true;
        io.write(0,Claimed);
        take=io.read(0);
        if(take!=Claimed || !readLow(io,Claimed))return false;
        step=2;
        io.write(4,0);
        io.write(0,Output);
        driven=io.read(0);down=io.read(4);
        if(driven!=Output || down || !readLow(io,Output))return false;
        step=3;return true;
    }
    template<class IO> bool forceLow(IO &io){
        if(step!=3 || !held || io.read(0)!=Output || io.read(8)!=0xe2)return false;
        io.write(4,0);io.wait();
        return readLow(io,Output);
    }
    template<class IO> bool stop(IO &io){
        if(!held)return released;
        if(io.read(8)!=0xe2)return false;
        unsigned value=io.read(0);
        if(value==Output){
            io.write(4,0);io.wait();
            if(!readLow(io,Output))return false;
            io.write(0,PullDown);
            releasing=io.read(0);
            if(releasing!=PullDown || !readLow(io,PullDown))return false;
            io.write(0,Claimed);
            value=io.read(0);
        }
        if(value==Claimed){
            if(!readLow(io,Claimed))return false;
            io.write(0,before);io.wait();
        }else if(value!=Idle)return false;
        after=io.read(0);finalOut=io.read(4);
        if(after!=before || finalOut!=priorOut || !readLow(io,Idle))return false;
        released=true;held=false;step=4;
        return true;
    }
};
}
