#include <cassert>
#include "K70Rtc.h"
#include <cstdio>
#include <cstdlib>
#include "K70PmicId.h"
#include "K70FrameStats.h"
#include "K70ChargeRing.h"
#include "K70SensorRpc.h"
#include "K70SscWire.h"
#include "K70SscAttribute.h"
#include "K70SscAux.h"
#include "K70ServiceAccess.h"
#include "K70PathCounts.h"
#include "K70DirPolicy.h"

static uint32_t mmio[4096];
static unsigned tx=0, reads=0;
static uint32_t rd(void*,unsigned reg) {return mmio[reg/4];}
static void wr(void*,unsigned reg,unsigned value) {
    if(reg==GENI_M_CMD0) {
        assert(value==0x08005e04 || value==0x10005e00);
        if(value==0x08005e04)++tx;else ++reads;
    }
    mmio[reg/4]=value;
}
static void pmic() {
    using namespace K70Pmic;
    GeniIo io={rd,wr,nullptr};GeniI2c g={};
    assert(prepare(g,io)<0 && tx==0);
    mmio[GENI_FW_REVISION/4]=0x303;mmio[GENI_CLK_CFG/4]=0x21;mmio[GENI_SCL_COUNTERS/4]=0x502c16;
    assert(prepare(g,io)==0 && g.address==0x2f);
    g.address=0x35;assert(pointer(g,0)!=0 && tx==0);assert(!prepare(g,io));assert(pointer(g,2)<0);
    for(unsigned i=0;i<4;i++) {
        assert(pointer(g,i%2)==0);assert(mmio[GENI_TX_LEN/4]==1);
        assert(geni_i2c_event(&g,GENI_M_TX_WATERMARK)==GeniPending && mmio[GENI_TX_FIFO/4]==i%2);
        assert(geni_i2c_event(&g,GENI_M_CMD_DONE)==GeniPending && mmio[GENI_RX_LEN/4]==1);
        mmio[GENI_RX_FIFO_STATUS/4]=1;mmio[GENI_RX_FIFO/4]=i%2?51:130;
        assert(geni_i2c_event(&g,GENI_M_CMD_DONE)==GeniDone && g.data==mmio[GENI_RX_FIFO/4]);
    }
    assert(tx==4 && reads==4 && identity(2,130,51,true,0));
    assert(!identity(1,130,51,true,0) && !identity(2,130,52,true,0) && !identity(2,130,51,false,0) && !identity(2,130,51,true,1));
    assert(!strcmp(reason(0x40000409,0,1),"address_nack") && !strcmp(reason(0x40000409,1,1),"data_nack"));
    assert(!strcmp(reason(0x2000,0,1),"arbitration") && !strcmp(reason(0x400,0,GeniReadDone),"read_nack"));
}
static void rpc() {
    using namespace K70Rpc;
    Msg m={};uint64_t page[512]={};
    assert(!encode(m,page,128,4096,1,1003,1004));
    assert(encode(m,page,sizeof page,0x6d0014000,4,1003,1004));
    assert(m.pid==0 && m.tid==1004 && (m.ctx&3)==2 && m.handle==1 && m.sc==65536 && m.size==4096);
    assert(page[0]==m.addr+640 && page[1]==4 && page[2]==1 && page[3]==m.addr && page[4]==4096 && page[80]==1003);
    Rsp r={m.ctx,0,0,12,2},out={};Slot s={};s.arm(4,m.ctx);
    assert(!decode(out,&r,12) && !decode(out,&r,20) && decode(out,&r,24));
    r.version=3;assert(!decode(out,&r,24));r.version=2;
    r.ctx=0x3a3;assert(!s.receive(r,24,4));r.ctx=m.ctx;
    r.flags=1;assert(!s.receive(r,24,4));r.flags=2;assert(!s.receive(r,24,4) && s.hints==2);
    r.flags=0;assert(!s.receive(r,24,3) && s.receive(r,24,4) && !s.receive(r,24,4));
    s.arm(5,m.ctx+65536);assert(!s.receive(r,24,5));r.ctx+=65536;
    assert(s.complete(TimedOut) && !s.receive(r,24,5));s.arm(5,r.ctx);
    assert(s.complete(Cancelled) && !s.receive(r,24,5));s.arm(6,r.ctx+65536);
    r.ctx+=65536;r.ret=(int32_t)0x80000484;r.flags=3;
    assert(s.receive(r,24,6) && s.result!=0);
}
static void wire() {
    using namespace K70Ssc;
    uint8_t pb[]={10,12,0,0,128,63,0,0,0,64,0,0,0,0,16,3};
    Sample s={};
    assert(sample(0,1025,100,0,{pb,sizeof pb},s)&&s.value[0]==1000 && s.value[1]==2000);
    assert(!sample(0,1025,100,100,{pb,sizeof pb},s) && !sample(0,1025,99,100,{pb,sizeof pb},s));
    assert(!sample(2,1025,100,0,{pb,sizeof pb},s) && !sample(1,1025,100,0,{pb,15},s));
    pb[4]=192;pb[5]=127;assert(!sample(4,1025,1,0,{pb,sizeof pb},s));
    uint8_t resp[]={2,4,0,0,0,0,0,16,8,0,1,0,0,0,0,0,0,0,17,4,0,0,0,0,0};
    QmiResult r={};assert(response(resp,sizeof resp,r)&&r.client==1);
    resp[10]=0;assert(response(resp,sizeof resp,r)&&r.mask==7&&!r.client);
    assert(!response(resp+7,sizeof resp-7,r) && !response(resp,7,r));
    resp[18]=16;assert(!response(resp,sizeof resp,r));resp[18]=17;
    assert(!response(resp,sizeof resp-1,r));resp[3]=1;assert(!response(resp,sizeof resp,r));

    // Attribute messages from the IDL. These are parser tests, never a device source.
    uint8_t attrs[]={
        10,16,8,0,18,12,10,10,18,8,'L','S','M','6','D','S','V',0,
        10,13,8,2,18,9,10,7,18,5,'a','c','c','e','l',
        10,8,8,3,18,4,10,2,40,1,
        10,8,8,21,18,4,10,2,40,1,
        10,15,8,16,18,11,10,9,33,0,0,0,0,0,0,0,0,
        10,11,8,6,18,7,10,5,29,0,0,32,65};
    Attributes x={};
    assert(x.parse({attrs,sizeof attrs},0,"accel") && x.usable() && x.rateMilli==10000);
    assert(x.parse({attrs,sizeof attrs},1,"gyro") && !x.usable());
    assert(x.parse({attrs,sizeof attrs},4,"accel") && !x.usable());
    assert(!x.parse({attrs,sizeof attrs-1},0,"accel"));
    attrs[52]=0;assert(x.parse({attrs,sizeof attrs},0,"accel") && !x.usable());
    attrs[52]=1;attrs[46]=3;assert(!x.parse({attrs,sizeof attrs},0,"accel"));
    PhysicalConfig cfg={};uint8_t hz[]={13,0,0,32,65};
    assert(cfg.parse({hz,sizeof hz},true) && cfg.rateMilli==10000);
    assert(!cfg.parse({hz,4},true) && !cfg.parse({hz,0},true));
    hz[4]=127;hz[3]=192;assert(!cfg.parse({hz,sizeof hz},true));
    uint8_t prox[]={8,1,16,9,24,3};
    assert(sample(3,769,2,1,{prox,6},s) && s.value[0]==1 && s.adc==9 && s.status==3);
    uint8_t aux[36]={10,32};aux[34]=16;aux[35]=3;
    assert(auxiliaryProx({aux,36},9,8) && !auxiliaryProx({aux,36},9,9));
    assert(!auxiliaryProx({aux,35},9,8));
    aux[32]=192;aux[33]=127;assert(!auxiliaryProx({aux,36},9,8));
    assert(!sample(3,769,2,1,{prox,2},s));
    prox[1]=2;assert(!sample(3,769,3,2,{prox,6},s));
    prox[1]=0;prox[5]=0;assert(!sample(3,769,3,2,{prox,6},s));
    uint8_t light[68]={10,64,0,0,32,65};light[66]=16;light[67]=3;
    assert(sample(2,1025,25,3,{light,68},s) && s.count==1 && s.value[0]==10000);
    assert(!sample(4,1025,25,3,{light,68},s) && !sample(2,1025,25,3,{light,67},s));
    light[64]=192;light[65]=127;
    assert(!sample(2,1025,25,3,{light,68},s));
    uint8_t wrong[]={10,8,0,0,0,0,0,0,0,0,16,3};
    assert(!sample(2,1025,25,3,{wrong,sizeof wrong},s));
}
static unsigned calls,failedAt,savedCount;static bool gidFault;
static struct stat saved;
static int localFixture(int fd,struct stat *st) {
    if(++calls==failedAt){errno=EIO;return -1;}
    if(fstat(fd,st))return -1;
    st->st_uid=501;st->st_gid=gidFault?99:501;return 0;
}
static int remember(unsigned i,const struct stat *st) {assert(i==2);++savedCount;saved=*st;return 0;}
static int failMode(int,mode_t){errno=EPERM;return -1;}
static void dirs() {
    char dir[]="/tmp/k70-r2-test-XXXXXX";assert(mkdtemp(dir));int root=open(dir,O_RDONLY|O_DIRECTORY);assert(root>=0);
    K70Receipt receipt;
    auto test=[&](bool apply,int (*op)(int,mode_t)=fchmod){calls=0;return k70Directory(root,2,"mobile/tmp",&receipt,apply,remember,op,localFixture);};
    assert(test(false)==K70Missing && mkdirat(root,"mobile",0700)==0);
    assert(symlinkat("..",root,"mobile/tmp")==0 && test(true)==K70Unexpected);
    assert(unlinkat(root,"mobile/tmp",0)==0 && mkdirat(root,"mobile/tmp",0700)==0);
    int fd=k70OpenDir(root,"mobile/tmp");assert(fd>=0 && fchmod(fd,0755)==0);
    assert(k70Directory(root,2,"mobile/../tmp",&receipt,true,remember,fchmod,localFixture)==K70Unexpected);
    gidFault=true;assert(test(true)==K70Unexpected && !savedCount);gidFault=false;
    assert(test(false)==K70WouldChange && !savedCount && test(true,failMode)==K70Failed);
    failedAt=3;assert(test(true)==K70Failed);failedAt=0;
    assert(fchmod(fd,saved.st_mode&07777)==0 && test(true)==K70Changed);
    unsigned prior=savedCount;assert(test(true)==K70Correct && prior==savedCount);
    struct stat st;assert(!fstat(fd,&st) && st.st_ino==saved.st_ino && !fchmod(fd,saved.st_mode&07777));
    assert(test(false)==K70WouldChange);close(fd);
    assert(!unlinkat(root,"mobile/tmp",AT_REMOVEDIR) && !unlinkat(root,"mobile",AT_REMOVEDIR));close(root);assert(!rmdir(dir));
}
int main(){
    uint8_t ipv[62]={};ipv[12]=8;ipv[14]=0x45;ipv[17]=28;ipv[23]=17;ipv[37]=53;ipv[39]=8;
    assert(k70DnsFamily(ipv,42,true)==4 && !k70DnsFamily(ipv,41,true) && !k70DnsFamily(ipv,42,false));
    ipv[20]=32;assert(!k70DnsFamily(ipv,42,true));
    ipv[12]=0x86;ipv[13]=0xdd;ipv[14]=0x60;ipv[20]=17;ipv[19]=8;ipv[55]=53;ipv[59]=8;
    assert(k70DnsFamily(ipv,62,false)==6 && !k70DnsFamily(ipv,61,false));
    ipv[20]=44;assert(!k70DnsFamily(ipv,62,false));

    assert(k70AccessMask("/var/mobile/tmp/a")==6);
    assert(k70AccessMask("/private/var/mobile/Library/Caches/test")==26);
    assert(k70AccessMask("/var/mobile/Media/PhotoData/a")==194);
    assert(k70AccessMask("/var/db/lockdown/a")==1);
    assert(!k70AccessMask("/private/var/mobile_tmp") && !k70AccessMask("/var/mobile/tmp/../x"));
    assert(k70AccessMask("/var/mobile/Library/Caches2/")==10);

    pmic();rpc();wire();dirs();
    for(unsigned r=0;r<256;++r){
        assert(K70Pmic::boardAllowed(2,0x82,0x33,r)==((r>=3 && r<=9) || r==14));
        assert(!K70Pmic::boardAllowed(1,0x82,0x33,r) && !K70Pmic::boardAllowed(2,0,0x33,r));
        assert(K70Pmic::surveyAllowed(2,0x82,0x33,r)==(r==4 || r==5 || r==14));
        assert(!K70Pmic::surveyAllowed(1,0x82,0x33,r) && !K70Pmic::surveyAllowed(2,0x82,0,r));
    }
    assert(K70Pmic::codeMv(1,0x58)==1200 && K70Pmic::codeMv(3,150)==2704);
    assert(K70Pmic::codeMv(7,200)==3104 && !K70Pmic::codeMv(8,1));
    K70Ssc::Attributes cal={};
    for(unsigned i=0;i<10;i++){
        assert(K70Ssc::selected(i,false,false)==(i<6));
        assert(K70Ssc::selected(i,true,false)==(i<8));
        assert(K70Ssc::selected(i,false,true)==(i==4));
        assert(!K70Ssc::selected(i,true,true));
    }
    assert(K70Ssc::fieldClass(768)==0 && K70Ssc::fieldClass(1022)==1);
    assert(K70Ssc::fieldClass(1025)==2 && K70Ssc::fieldClass(769)==3);
    assert(!K70Ssc::requestCalEvents(cal));
    cal.type=cal.available=true;cal.stream=1;cal.mask=1u<<16;
    assert(K70Ssc::requestCalEvents(cal));
    cal.physical=true;assert(!K70Ssc::requestCalEvents(cal));
    cal.physical=false;cal.stream=0;assert(!K70Ssc::requestCalEvents(cal));
    // Offline protobuf shape checks. A parsed vector is deliberately not lux.
    K70Ssc::LightVector vec={};
    uint8_t payload[68]={10,64};payload[66]=16;payload[67]=3;
    for(unsigned n=0;n<sizeof payload;n++)assert(!vec.decode({payload,n}));
    assert(vec.decode({payload,68}) && vec.dims==16 && vec.status==3);
    payload[67]=0;assert(!vec.decode({payload,68}));payload[67]=3;
    payload[65]=0x7f;payload[64]=0x80;assert(!vec.decode({payload,68}));
    K70Pmic::ReadSet set={};
    assert(!set.verified() && !set.append(3,14,128,100) && !set.append(2,3,128,100));
    for(unsigned j=0;j<18;j++){
        unsigned col=j%9;
        assert(set.append(j+2,col==0 || col==8?14:col+2,col==0 || col==8?128:42,140+j));
    }
    assert(set.verified() && !set.append(20,14,128,100));
    set.value[1][1]++;assert(!set.verified());set.value[1][1]--;
    set.value[1][0]|=1;assert(!set.verified());
    using K70Rtc::initial;
    assert(initial(200,0,0,150,1750000000)==1750000200);
    assert(!initial(149,0,0,150,1750000000) && !initial(200,1,0,150,1750000000));
    assert(!initial(200,0,1750000300,150,1750000000) && !initial(86551,0,0,150,1750000000));
    assert(!initial(200,0,0,150,0xffffffffu));
    K70FrameStats f={};
    for(unsigned i=0;i<1000;i++)k70_frame_stats_on_flip(&f,1+9000*i+(i>=20?500000:0),0,0,0);
    assert(f.ring_count==512 && f.all_count==999 && f.all_max_us==509000 && f.idle_gaps==1);
    k70_frame_pp(&f,20,1);k70_frame_pp(&f,30,1);k70_frame_pp(&f,40,0);
    assert(f.pp_count==2 && f.pp_intervals==1 && f.pp_lost==1);
    static K70ChargeRing ring;K70ChargeSample a={};a.online=1;
    for(unsigned i=0;i<365;i++){a.uptime_ms=1+1000*i;k70_chg_ring_record(&ring,&a,0);}
    a.online=0;k70_chg_ring_record(&ring,&a,0);k70_chg_ring_record(&ring,&a,0);
    a.online=1;a.usb_type=1;k70_chg_ring_record(&ring,&a,0);
    assert(ring.frozen.count==366 && ring.frozen.gen==1 && !ring.frozen_wall.count);
    puts("PASS round2: GENI ID, FastRPC, SSC, isolated directory rollback, frame gaps, unclassified cable retention");
}
