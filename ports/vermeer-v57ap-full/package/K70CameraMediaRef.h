// SPDX-License-Identifier: BSD-2-Clause-Patent
// Borrow one runtime PM reference on the existing Iris core. Only the
// locked callbacks touch the core. Neither the IRQ worker nor suspend work
// may be blocked by the long camera transaction.
#pragma once
#include <stdint.h>
namespace K70Slot2 {
namespace MediaRef {
struct Report {
    unsigned before,active,ending,after,got,put,crossed,waitMs;
    uint64_t start,due,finish;
    int rc,close;
};
template<class Port> struct Hold {
    using Handle=typename Port::Handle;
    Port &p;
    Report &r;
    Handle token=nullptr;
    bool good(Handle h){
        return h && p.ready(h) && h->powered && !h->suspended && !h->recoveries &&
            !h->last_error && p.ack();
    }
    int take(){
        if(token || r.got || r.put || r.start)return -1;
        return p.locked([&](Handle h)->int{
            if(!good(h) || (r.before=h->usage))return -2;
            r.start=p.now();
            if(!r.start || r.start<h->last_busy_ms || !p.delay() ||
               h->last_busy_ms>UINT64_MAX-p.delay())return -3;
            r.due=h->last_busy_ms+p.delay();
            if(r.start>=r.due)return -4;
            // Core is already active, so get cannot resume an idle device.
            if(p.get(h))return -5;
            token=h;
            r.got=1;
            r.active=h->usage;
            if(r.active!=1 || !good(h))return -6;
            return 0;
        });
    }
    // Standby regression only. The receiver must already be off and the
    // SMMU unbound. Leave the worker free to run at its original deadline.
    bool cover(){
        if(!token || !r.got || r.put || r.rc || r.crossed)return false;
        const auto now=p.now();
        if(now<r.start || r.due>UINT64_MAX-30)return false;
        if(now<r.due+30){
            auto d=r.due+30-now;
            if(d>p.delay()+30)return false;
            r.waitMs=unsigned(d);
            p.pause(r.waitMs);
        }
        return p.now()>=r.due+30;
    }
    int drop(){
        if(!token || !r.got || r.put)return -7;
        return p.locked([&](Handle h)->int{
            if(h!=token || !h->usage)return -8;
            r.finish=p.now();
            r.ending=h->usage;
            const bool owned=good(h) && r.ending==1 && r.finish>=r.start &&
                r.due==h->last_busy_ms+p.delay();
            r.crossed=owned && r.finish>=r.due;
            // Drop exactly our get, even if a subsequent protocol check
            // failed. The native put schedules the next real autosuspend.
            p.put(h);
            token=nullptr;
            r.put=1;
            r.after=h->usage;
            return owned && !r.after && good(h)?0:-9;
        });
    }
};
}
}
