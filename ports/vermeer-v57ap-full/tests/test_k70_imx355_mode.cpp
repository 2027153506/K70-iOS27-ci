// Host-side rejection and ordering checks against the extracted local mode.
#include "vermeer355.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
int main(){
    static_assert(sizeof vermeer355/sizeof vermeer355[0]==ModeCount,"stock mode length");
    assert(approvedMode(vermeer355,ModeCount));
    Reg table[ModeCount]={};
    for(size_t i=0;i<ModeCount;i++)table[i]=vermeer355[i];
    assert(!approvedMode(nullptr,ModeCount) && !approvedMode(table,ModeCount-1));
    for(unsigned i=0;i<ModeCount;i++){
        const Reg r=table[i];
        for(unsigned bit=0;bit<16;bit++){
            table[i].address=uint16_t(r.address^(1u<<bit));
            assert(!approvedMode(table,ModeCount));
        }
        table[i]=r;
        for(unsigned bit=0;bit<8;bit++){
            table[i].value=uint8_t(r.value^(1u<<bit));
            assert(!approvedMode(table,ModeCount));
        }
        table[i]=r;
    }
    ModeReceipt rec={}; Resources board={2,4,2700000,2700000,1200000,1200000,true,false,false,true};
    CciResult a={};
    assert(!rails(board) && applyMode({},board,1,a,a,table,rec)<0);
    assert(!rec.wrote && !rec.verified && !rec.orientationRead);
    std::puts("Host only: exact extracted 54-register mode, 1296 single-bit changes refused, blocked rails leave zero writes.");
}
