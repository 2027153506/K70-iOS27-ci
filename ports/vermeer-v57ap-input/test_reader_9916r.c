// SPDX-License-Identifier: BSD-3-Clause
// Run unmodified QcomGeniSpi against its own register model. Intercept only
// receive FIFO words to supply synthetic Berlin D replies to decoded read requests.
#include "reader_9916r.h"
#define main upstream_tests
#include "Test/geni-spi.c"
#undef main

static struct sim model;
static struct geni_spi engine;
static struct k70_reader reader;
static uint8_t version_reply[28], info_reply[1024], packet_reply[90];
static unsigned transfers, faults_at, events, lifts, changes;
static uint32_t lengths[4], addresses[4];

static void put16(uint8_t *p, unsigned v) {
    p[0]=(uint8_t)v;
    p[1]=(uint8_t)(v>>8);
}
static void checksum16(uint8_t *p, unsigned n) {
    unsigned total=0;
    for (unsigned i=0; i+2<n; ++i) total+=p[i];
    put16(p+n-2,total);
}
static void reply_id(unsigned n) {
    memset(version_reply,0,sizeof version_reply);
    memcpy(version_reply+10,"9916R",5);
    memcpy(version_reply+18,"\x05\x80\x02\x89",4);
    checksum16(version_reply,28);
    memset(info_reply,0,sizeof info_reply);
    put16(info_reply,n);
    put16(info_reply+6,0x5610);
    put16(info_reply+8,0x653a);
    info_reply[10]=0x5a;
    unsigned misc=37;
    put16(info_reply+misc+44,0x4320);
    put16(info_reply+misc+46,1);
    put16(info_reply+misc+48,8);
    put16(info_reply+misc+50,8);
    put16(info_reply+misc+138,14400);
    put16(info_reply+misc+140,32000);
    checksum16(info_reply,n);
}
static void reply_contacts(unsigned count, unsigned x) {
    memset(packet_reply,0,sizeof packet_reply);
    packet_reply[0]=0x80;
    packet_reply[2]=(uint8_t)count;
    checksum16(packet_reply,8);
    for (unsigned i=0; i<count; ++i) {
        uint8_t *p=packet_reply+8+8*i;
        p[0]=(uint8_t)(i<<4);
        put16(p+2,x+i*10);
        put16(p+4,31999-i*10);
        put16(p+6,i+1);
    }
    if (count) checksum16(packet_reply+8,count*8+2);
}

static uint32_t read_sim(void *ctx, uint32_t reg) {
    struct sim *s=ctx;
    if (reg!=SE_GENI_RX_FIFOn) return se_rd(ctx,reg);
    unsigned start=s->rxh*4;
    CHECK(s->rxh < s->rxt);
    (void)se_rd(ctx,reg);
    if (start<8) return 0xa5a5a5a5;  // Dummy bytes must never appear in decoded data.
    const uint8_t *b=s->seen_tx;
    CHECK(s->seen_n>=8 && b[0]==0xf1 && b[5]==0xff && b[6]==0xff && b[7]==0xff);
    uint32_t addr=((uint32_t)b[1]<<24)|((uint32_t)b[2]<<16)|((uint32_t)b[3]<<8)|b[4];
    const uint8_t *src=0;
    unsigned size=0;
    switch (addr) {
    case 0x10014: src=version_reply; size=28; break;
    case 0x10070: src=info_reply; size=sizeof info_reply; break;
    case 0x14320: src=packet_reply; size=26; break;
    case 0x14320+26: src=packet_reply+26; size=64; break;
    default: FAIL("unexpected read %x",addr);
    }
    CHECK(transfers<4 && s->tx_total==s->rx_total && s->tx_total<=8+size);
    addresses[transfers-1]=addr;
    lengths[transfers-1]=(uint32_t)s->tx_total-8;
    uint32_t v=0;
    for (unsigned i=0; i<4 && start+i<s->rx_total; ++i) {
        CHECK(s->seen_n>start+i && b[start+i]==0);
        v|=(uint32_t)src[start+i-8]<<(8*i);
    }
    return v;
}
static void write_sim(void *ctx, uint32_t reg, uint32_t v) {
    if (reg==SE_GENI_M_CMD0) {
        CHECK(v==(GENI_M_CMD_TX_RX<<GENI_M_OPCODE_SHIFT));
        model.inject_error=(++transfers==faults_at);
    }
    se_wr(ctx,reg,v);
}
static void reset_counts(void) {
    events=lifts=changes=transfers=faults_at=0;
    model.inject_error=model.stuck=0;
}
static void emit(void *ctx, unsigned slot, enum k70_phase phase, const struct k70_contact *p) {
    CHECK(!ctx && slot<10 && p->y==3199-slot && p->width==slot+1);
    if (phase==K70_LIFT) lifts++;
    else if (phase==K70_MOVE) changes++;
    else CHECK(phase==K70_DOWN);
    ++events;
}
int main(void) {
    CHECK(upstream_tests()==0);
    make(&model,&engine);
    engine.se.rd=read_sim;
    engine.se.wr=write_sim;
    engine.poll_only=1;
    CHECK(!geni_spi_init(&engine));
    CHECK(!geni_spi_setup(&engine,0,0));
    CHECK(!geni_spi_set_clock(&engine,15000000,120000000,0));  // Model input only.
    struct k70_contacts state={0};
    CHECK(k70_reader_sample(&reader,&state,emit,0)==K70_BAD && !transfers);
    for (unsigned n=181; n<=1023; ++n) {
        reset_counts();
        reply_id(n);
        CHECK(k70_reader_probe(&reader,&engine)==K70_OK && transfers==3);
        CHECK(addresses[0]==0x10014 && addresses[1]==0x10070 && addresses[2]==0x10070);
        CHECK(lengths[0]==28 && lengths[1]==2 && lengths[2]==n);
        CHECK(reader.sensor.event_address==0x14320 && reader.sensor.units_per_pixel==10);
    }
    for (unsigned count=0; count<=10; ++count) {
        reset_counts();
        reply_contacts(count,1000);
        CHECK(k70_reader_sample(&reader,&state,emit,0)==K70_OK);
        CHECK(transfers==(count>2?2u:1u) && addresses[0]==0x14320 && lengths[0]==26);
        if (count>2) CHECK(addresses[1]==0x14320+26 && lengths[1]==8*(count-2));
        CHECK(state.mask==(1u<<count)-1 && events==(count?1u:0u) && !lifts && !changes);
        for (unsigned i=0; i<count; ++i) CHECK(state.point[i].x==100+i);
    }
    struct k70_contacts saved=state;
    reply_contacts(10,1010);
    for (unsigned step=1; step<=2; ++step) {
        reset_counts();
        faults_at=step;
        CHECK(k70_reader_sample(&reader,&state,emit,0)==GENI_ERR_IO && !events);
        CHECK(!memcmp(&state,&saved,sizeof state));
    }
    reset_counts();
    model.stuck=1;
    CHECK(k70_reader_sample(&reader,&state,emit,0)==GENI_ERR_TIMEOUT && !events);
    CHECK(!memcmp(&state,&saved,sizeof state) && model.writes_abort);
    for (unsigned i=0; i<90; ++i) {
        reset_counts();
        packet_reply[i]^=1;
        CHECK(k70_reader_sample(&reader,&state,emit,0)==K70_BAD && !events);
        CHECK(!memcmp(&state,&saved,sizeof state));
        packet_reply[i]^=1;
    }
    reset_counts();
    CHECK(k70_reader_sample(&reader,&state,emit,0)==K70_OK && changes==10);
    reset_counts();
    reply_contacts(0,0);
    CHECK(k70_reader_sample(&reader,&state,emit,0)==K70_OK && lifts==10 && state.mask==0);
    reset_counts();
    version_reply[10]^=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && transfers==1 && !reader.engine);
    reset_counts();
    reply_id(1024);
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && transfers==2 && !reader.engine);
    reset_counts();
    reply_id(181);
    info_reply[9]^=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && transfers==3 && !reader.engine);
    reset_counts();
    engine.cur_speed_hz++;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && !transfers);
    engine.cur_speed_hz--;
    engine.last_cs=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && !transfers);
    engine.last_cs=0;
    engine.last_mode=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && !transfers);
    engine.last_mode=0;
    engine.use_dma=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && !transfers);
    engine.use_dma=0;
    engine.info.fifo_disabled=1;
    CHECK(k70_reader_probe(&reader,&engine)==K70_BAD && !transfers);
    puts("PASS 843 synthetic info lengths, 0-10 contacts, split reads, 90 corruptions, I/O failure and timeout");
    return 0;
}
