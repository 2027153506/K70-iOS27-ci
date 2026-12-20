#include <cassert>
#include <cstdio>
#include "K70RouteView.h"
int main(){
    uint8_t v[92+16+16+4]={};
    K70RouteHeader h={};h.bytes=sizeof v;h.type=0x14;h.version=5;h.index=3;h.flags=3;h.addrs=7;
    auto run=[&](K70Defaults &out){memcpy(v,&h,sizeof h);return k70ReadDefaults(v,sizeof v,3,&out);};
    v[92]=16;v[93]=2;v[108]=16;v[109]=2;v[112]=10;
    K70Defaults a={};
    assert(run(a) && a.global==1 && !a.scoped);
    h.flags|=0x1000000;assert(run(a) && a.scoped==1 && !a.global);
    for(unsigned i=0;i<sizeof v;i++)assert(!k70ReadDefaults(v,i,3,&a) && a.scoped==1);
    h.flags|=0x8;assert(run(a) && !a.scoped);h.flags=3;
    v[96]=1;assert(run(a)&&!a.global);v[96]=0;
    v[112]=0;assert(run(a)&&!a.global);v[112]=10;
    h.index=5;assert(run(a)&&!a.global);h.index=3;
    v[124]=8;assert(!run(a));v[124]=0;
    v[92]=255;assert(!run(a));v[92]=16;
    h.bytes=0;assert(!run(a));h.bytes=sizeof v;
    h.version=4;assert(!run(a));
    puts("PASS route header, exclusive scope, exclusions, truncation");
}
