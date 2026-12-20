// SPDX-License-Identifier: BSD-2-Clause-Patent
// Called by AuxSensor only in the qualified master-zero identity image.
static_assert(K70_WIDE_SELECT==2 && K70_IMX_TEST==17 && port.slot==0);
struct AuxDriver:SupplyDriver {
    AuxDriver(Watch &watch,HubI2c &driver):SupplyDriver{watch,driver}{}
    bool ready()const{
        return !aux.held && wideBaseline(w) && wideDig.valid && wideDig.step==1 && !wideDig.owned &&
            hub.held && !hub.cmdBad && !hub.writes && hub.bus.address==K70Pmic::Address &&
            receipt.issued && !receipt.rc && receipt.clean && fixedOff(after[0]) && fixedOff(after[1]);
    }
    bool acquire(){return ready();}
    bool digOn(){
        if(!readyAfterHub() || !lease.held || !resetIsLow() || wideDig.step!=1)return false;
        if(!wideCommand(w,1,RailAction::Enable))return false;
        wideDig.step=2;
        return wideDig.owned;
    }
    bool readyAfterHub()const{
        return wideDig.valid && hub.held && !hub.cmdBad && hub.writes==3 && powerLog.pairs==2 &&
            powerLog.enable[2]==WideRails::Both && hub.bus.address==K70Pmic::Address;
    }
    bool digReady(){return wideDig.step==2 && wideDig.owned && wideSample(w,true);}
    bool vioReady(){
        if(!SupplyDriver::vioReady())return false;
        if(wideDig.step==1)return !wideDig.owned && !wideDig.vote[1].issued;
        return readyAfterHub() && digReady();
    }
    bool digOff(){
        if(wideDig.owned && !wideCommand(w,2,RailAction::Disable))return false;
        if(wideDig.owned)return false;
        for(unsigned j=0;j<2;j++){IODelay(1100);if(!wideSample(w,false))return false;}
        wideDig.step=3;
        return true;
    }
};
