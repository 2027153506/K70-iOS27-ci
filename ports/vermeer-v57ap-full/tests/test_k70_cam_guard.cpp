// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraGuard.h"
#include <cassert>
#include <cstdio>
struct Test {
    unsigned calls=0,off=0,fail=0;
    bool busy=false;
    bool acquire(){assert(!busy);if(++calls==fail)return false;busy=true;return true;}
    void release(){assert(busy);busy=false;++off;}
};
int main(){
    for(unsigned d=0;d<4;d++){
        for(unsigned good=0;good<2;good++){
            Test t;t.fail=d;
            {
                K70Slot2::Receiver::SessionLock<Test> guard(t);
                unsigned n=0;
                const auto run=[&]()->int{
                    assert(!guard.ready() && !t.busy && !n++);
                    assert(guard.outside([](){return 0;})==-901);
                    if(!t.acquire())return -50;
                    t.release();
                    return good?0:-23;
                };
                int v=guard.outside(run);
                assert(v==(d==1?-901:d==2?-50:d==3?-902:good?0:-23));
                assert(n==unsigned(d!=1));
                assert(guard.ready()==(d==0 || d==2));
                assert(guard.outside(run)==-901);
            }
            assert(!t.busy && t.calls==t.off+unsigned(d!=0));
        }
    }
    for(unsigned d=0;d<5;d++){
        Test t;t.fail=d;
        {
            K70Slot2::Receiver::SessionLock<Test> g(t);
            assert(g.during([](){return 0;})==-903);
            const int rc=g.outside([&]()->int{
                assert(!t.busy && !g.ready());
                if(!t.acquire())return -50;
                t.release();
                const int r=g.during([&](){
                    assert(t.busy && g.ready());
                    assert(g.during([](){return 0;})==-903);
                    assert(g.outside([](){return 0;})==-901);
                    return -42;
                });
                assert(!t.busy && !g.ready() && g.during([](){return 0;})==-903);
                return r;
            });
            assert(rc==(d==1?-901:d==2?-50:d==3?-904:d==4?-902:-42));
            assert(g.during([](){return 0;})==-903);
        }
        assert(!t.busy && t.calls==t.off+unsigned(d!=0));
    }
    std::puts("HOST ONLY: camera lock ownership, no recursive entry, 8 exit cases + 5 powered cases");
}
