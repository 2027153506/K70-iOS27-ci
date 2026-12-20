// SPDX-License-Identifier: BSD-3-Clause
// Host only. Use the exact ring implementation. Make stale reads
// observable with a deterministic byte stream across many wraps.
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <pthread.h>
#include <sched.h>
#include <string.h>
#define K70_DEBUG_HOST_TEST 1
#define K70_HOST_TEST 1
#define K70_DEBUG_ASYNC_READER 1
#define K70_RING_SIZE 4096u
#define FALSE 0
typedef int boolean_t;
static _Thread_local boolean_t enabled=1;
static boolean_t ml_set_interrupts_enabled(boolean_t v){boolean_t old=enabled;enabled=v;return old;}
#define os_atomic_cmpxchg(a,b,c,order) atomic_compare_exchange_strong_explicit((a),&(uint32_t){(b)},(c),memory_order_##order,memory_order_relaxed)
#define os_atomic_add(a,b,order) atomic_fetch_add_explicit((a),(b),memory_order_##order)
#define os_atomic_load(a,order) atomic_load_explicit((a),memory_order_##order)
#define os_atomic_store(a,b,order) atomic_store_explicit((a),(b),memory_order_##order)
#include "../k70_full_debug.c"
static char stream(uint64_t seq){
    seq^=seq>>17;seq*=0x8e96b95d4666e8b9ull;return (char)(seq>>45);
}
static void add(unsigned n){
    char a[2*K70_RING_SIZE+17];
    uint64_t x=k70_debug_total();
    assert(n<=sizeof(a));
    for(unsigned j=0;j<n;j++)a[j]=stream(x+j);
    k70_debug_append(a,(int)n);
    assert(enabled && k70_debug_total()==x+n && k70_debug_total_raw()==x+n);
}
static unsigned readWindow(uint64_t *pos,unsigned count){
    char data[K70_RING_SIZE+32];memset(data,0x5c,sizeof(data));
    uint64_t start=*pos;
    unsigned n=k70_debug_copy(pos,data+8,count);
    assert(n<=count && n<=K70_RING_SIZE && (*pos>=start+n || !n));
    if(!n)assert(*pos==start);
    for(unsigned i=0;i<n;i++)assert(data[8+i]==stream(*pos-n+i));
    for(unsigned i=0;i<8;i++)assert(data[i]==0x5c && data[sizeof(data)-1-i]==0x5c);
    return n;
}
static atomic_bool done;
static void *writer(void *unused){
    (void)unused;
    for(unsigned i=0;i<40000;i++){
        add(1+(i*107)%1033);
        if(!(i%16))sched_yield();
    }
    atomic_store_explicit(&done,true,memory_order_release);return NULL;
}
static void *reader(void *unused){
    (void)unused;uint64_t pos=0;unsigned reads=0;
    for(;;){
        unsigned n=readWindow(&pos,2048);
        if(!n){
            if(atomic_load_explicit(&done,memory_order_acquire) && pos==k70_debug_total())break;
            sched_yield();
        }else reads++;
    }
    assert(reads>0 && k70_debug_total()==pos);
    return NULL;
}
int main(void){
    uint64_t pos=0;
    assert(!readWindow(&pos,17));
    add(33);assert(readWindow(&pos,17)==17 && readWindow(&pos,0)==0);
    uint64_t bad=k70_debug_total()+1;assert(!readWindow(&bad,5));
    add(4096);assert(readWindow(&pos,4096)==4096);
    add(8192+17);assert(readWindow(&pos,4096)==4096);
    add(256);
    // A writer has already reserved enough space to overwrite the
    // cursor but has not yet published a new total.
    uint64_t old=k70_debug_total();
    __atomic_store_n(&k70_reserved_end,old+4096,__ATOMIC_RELAXED);
    assert(!readWindow(&pos,256) && pos==old-256);
    add(4096);assert(readWindow(&pos,4096)==4096);
    atomic_store(&k70_log_lock,1);pos-=32;
    assert(readWindow(&pos,32)==32 && k70_debug_total()==pos && k70_debug_lock_val());
    k70_debug_append("abcd",4);
    assert(enabled && k70_debug_dropped()==4 && k70_debug_total()==pos);
    atomic_store(&k70_log_lock,0);
    pthread_t a,b,c;assert(!pthread_create(&a,NULL,reader,NULL) && !pthread_create(&b,NULL,reader,NULL));
    assert(!pthread_create(&c,NULL,writer,NULL));
    assert(!pthread_join(c,NULL) && !pthread_join(b,NULL) && !pthread_join(a,NULL));
    assert(k70_debug_dropped()==4 && k70_debug_calls_raw()==40006);
    printf("HOST ONLY: concurrent copies, overwrite rejection, bounded lock failure and cursor checks, bytes=%llu\n",
        (unsigned long long)k70_debug_total());
}
