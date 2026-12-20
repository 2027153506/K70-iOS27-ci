// SPDX-License-Identifier: MIT
#include "K70MotionFlow.h"
#include <cassert>
#include <cstdio>
int main(){
    for(unsigned i=0;i<11;i++){
        K70ReportWindow seen{};
        assert(!k70ReportMoved(&seen,8,1,1,1,1000000000,1010000000,20000000));
        // Only a fresh reading from the same registry ID and native
        // driver can show evidence of progress.
        auto a=seen;
        assert(!k70ReportMoved(&a,8,1,1,1,1020000000,1030000000,40000000));
        uint64_t b=2000000000,e=2010000000;
        long long age=20000000;
        if(i==6)age=-1;
        if(i==7)age=250000001;
        if(i==8)e=b-1;
        if(i==9)e=b+100000001;
        if(i==10)b=e=20000000;
        assert(!k70ReportMoved(&seen,i==1?9:i==2?0:8,i!=3,i==4?-1:1,i!=5,b,e,age) || i==0);
        if(i==0)assert(seen.earliest==1980000000 && seen.latest==1990000000);
        if(i)assert(!k70ReportMoved(&seen,8,1,1,1,3000000000,3010000000,0));
        assert(k70ReportMoved(&seen,8,1,1,1,4000000000,4010000000,250000000));
    }
    puts("native flow: identity changes, invalid age and stale observations rejected");
}
