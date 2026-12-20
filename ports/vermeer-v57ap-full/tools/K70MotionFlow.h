// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>
// The native event driver's LastReportTime is an age in nanoseconds.
// Track the bounds of two actual observations, never an inferred rate.
typedef struct {uint64_t entry,earliest,latest;} K70ReportWindow;
static inline int k70ReportMoved(K70ReportWindow *last,uint64_t entry,int native,int supported,
        int parsed,uint64_t before,uint64_t after,int64_t age) {
    K70ReportWindow old=*last;
    *last=(K70ReportWindow){0,0,0};
    if(!entry || !native || supported!=1 || !parsed || !before || after<before ||
       after-before>100000000 || age<0 || age>250000000 || before<=(uint64_t)age)return 0;
    last->entry=entry;
    last->earliest=before-(uint64_t)age;
    last->latest=after-(uint64_t)age;
    return old.entry==entry && old.latest && old.latest<last->earliest &&
        last->earliest-old.latest>1000000;
}
