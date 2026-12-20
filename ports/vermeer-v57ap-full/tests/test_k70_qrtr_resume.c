// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "QcomQrtr.h"
static uint32_t reply[13];
static unsigned rx,tx;
static int send_reply(void *ctx,const uint8_t *b,uint32_t bytes) {
    assert(bytes==sizeof reply);
    if(ctx)return -1;
    memcpy(reply,b,bytes);++tx;return 0;
}
static void receive(void *ctx,QcomQrtr *q,uint32_t receiver,uint32_t node,uint32_t port,const uint8_t *data,uint32_t length){
    assert(ctx==0 && q && receiver==0x420 && node==5 && port==23 && length==4 && data[0]==1);++rx;
}
int main(void) {
    QcomQrtr bus;
    qcom_qrtr_init(&bus,1,send_reply,0);
    bus.remote_node=5;
    assert(!qcom_qrtr_add_service(&bus,0,0,0x420,receive,0));
    uint32_t p[]={1,1,5,23,1,4,1,0x420,1};
    uint32_t expected[]={1,7,1,0x420,0,20,5,23,7,1,0x420,0,0};
    for(unsigned i=0;i<40;++i) {
        p[4]=(i%5==4);
        assert(!qcom_qrtr_receive(&bus,(const uint8_t*)p,sizeof p));
        assert(tx==(i+1)/5 && rx==i+1);
        if(p[4])assert(!memcmp(reply,expected,sizeof expected));
    }
    p[6]=9;assert(qcom_qrtr_receive(&bus,(uint8_t*)p,sizeof p));
    p[6]=1;p[2]=4;assert(qcom_qrtr_receive(&bus,(uint8_t*)p,sizeof p));
    p[2]=5;assert(qcom_qrtr_receive(&bus,(uint8_t*)p,sizeof p-1));
    assert(tx==8 && rx==40 && bus.resumes_sent==8 && bus.rx_bad==3);
    bus.send_context=&bus;
    assert(!qcom_qrtr_receive(&bus,(uint8_t*)p,sizeof p));
    assert(tx==8 && bus.tx_refused==1 && bus.resumes_sent==8 && rx==41);
}
