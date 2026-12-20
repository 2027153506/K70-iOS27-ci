// SPDX-License-Identifier: BSD-2-Clause-Patent
// Protocol-only fault cases. Never fed to a device or included as evidence.
#include "K70SscAux.h"
#include <cassert>
#include <cstdio>
int main() {
    using namespace K70Ssc;
    for(unsigned n=0;n<=10;n++) {
        assert(selected(n,false,false,true)==(n<6||n==8));
        assert(!selected(n,true,false,true) && !selected(n,false,true,true));
    }
    Pending map[16]={};uint16_t seq=1;
    for(unsigned i=1;i<=9;i++)assert(commitTxn(map,i,i-1,Request::Lookup));
    assert(reserveTxn(seq,map,8)==9 && seq==10);
    assert(map[9].txn==9 && map[1].txn==1);
    assert(!commitTxn(map,17,8,Request::Attributes));
    seq=17;
    auto t=reserveTxn(seq,map,8);
    assert(t==25 && seq==26);
    assert(map[9].txn==9); // send failed or unanswered: old transaction stays live
    assert(commitTxn(map,t,8,Request::Attributes));
    assert(map[9].txn==25 && map[1].slot==0 && map[1].txn==1);
    assert(!commitTxn(map,0,0,Request::Rate) && !commitTxn(map,65536,0,Request::Rate));
    seq=65535;assert(reserveTxn(seq,map,3)==65535 && !seq && !reserveTxn(seq,map,3));
    assert(!reserveTxn(seq,map,9));
    ProximityComparison c={};bool edge=false;
    const uint8_t far[]={8,0,16,0,24,3},near[]={8,1,16,0,24,3};
    const uint8_t bad[]={8,2,16,0,24,3},low[]={8,1,16,0,24,1};
    assert(c.accept(769,{far,sizeof far},1,edge) && edge && c.changes==0);
    assert(c.accept(769,{far,sizeof far},2,edge) && !edge);
    assert(!c.accept(769,{near,sizeof near},2,edge) && !edge);
    assert(!c.accept(769,{near,sizeof near-1},3,edge));
    assert(!c.accept(769,{bad,sizeof bad},3,edge));
    assert(!c.accept(769,{low,sizeof low},3,edge));
    assert(!c.accept(1031,{near,sizeof near},3,edge));
    assert(c.state==0 && c.invalid==5 && c.observations==2 && c.last==2);
    assert(c.accept(769,{near,sizeof near},3,edge) && edge);
    assert(c.accept(769,{far,sizeof far},4,edge) && edge && c.changes==2);
    std::puts("Host only: distinct subscriptions, occupied transaction slots, retry and wrap, stale or invalid logical events rejected.");
}
