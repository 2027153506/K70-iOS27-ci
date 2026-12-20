// SPDX-License-Identifier: BSD-2-Clause-Patent
// Topology from the two live board trees. The chosen lens is a build
// constant. Never scan another CCI bus when a diagnostic fails.
#pragma once
#include <stdint.h>
#ifndef K70_AUX_SLOT
#define K70_AUX_SLOT 2
#endif
namespace K70Ports {
struct Port {
    unsigned slot,cci,m,phy,mclk,gpio[4];
    uint32_t addr,reg,regBytes,id;
    uint32_t cciCmd,cciGate,mclkCmd,mclkGate;
    constexpr uint32_t physical() const{return 0xac15000u+cci*0x1000u;}
};
constexpr Port all[]={
    {0,0,0,5,2,{102,110,111,118},0x10,0x300a,2,0x5650,0x13900,0x13a2c,0x15260,0x1538c},
    {1,2,0,4,0,{100,74,75,120},  0x10,0x300a,2,0x5616,0x13b60,0x13c8c,0x15000,0x1512c},
    {2,0,1,2,1,{101,112,113,117},0x1a,0x0016,2,0x0355,0x13900,0x13a2c,0x15130,0x1525c},
    {3,1,0,3,3,{103,114,115,119},0x37,0x00f0,1,0x02e0,0x13a30,0x13b5c,0x15390,0x154bc}
};
static_assert(K70_AUX_SLOT>=0 && K70_AUX_SLOT<=3,"camera slot");
constexpr Port selected=all[K70_AUX_SLOT];
static_assert(selected.cciGate==selected.cciCmd+0x12c && selected.mclkGate==selected.mclkCmd+0x12c,"clock map");
}
