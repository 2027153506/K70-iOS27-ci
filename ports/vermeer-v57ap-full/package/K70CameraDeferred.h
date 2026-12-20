// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the exclusive CSID edge on a quiet receiver. Do not raise an
// interrupt or issue any peripheral command. The ISR stays permanent.
#pragma once
namespace K70Slot2 {
namespace Deferred {
struct Log {
    unsigned attempt,active,disabled,polls,quiet,restored;
    int rc,enable,mask,verify;
};
template<class IO> struct Standby {
    IO &io;Log &s;
    int run(){
        if(s.attempt || s.rc || s.active || s.restored || !io.ready() ||
           !io.disabled() || !io.quiet())return -1;
        s.attempt=1;
        s.enable=io.enable();
        int err=s.enable?-2:0;
        if(!err){
            for(unsigned i=0;i<2;i++){
                io.pause();
                if(!io.active()){err=-3;break;}
                ++s.active;
                if(!io.quiet()){err=-4;break;}
                ++s.quiet;
            }
        }
        // Even an ambiguous enable may have reached the distributor.
        s.mask=io.mask();
        for(unsigned i=0;i<40;i++){
            io.pause();++s.polls;
            s.verify=io.check();
            if(!s.verify){s.disabled=1;break;}
        }
        if(s.mask || !s.disabled || !io.quiet() || !io.ready() || !io.disabled())return -5;
        s.restored=1;
        return err;
    }
};
}
}
