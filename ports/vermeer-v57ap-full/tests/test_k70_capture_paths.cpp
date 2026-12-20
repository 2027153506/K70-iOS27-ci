#include <cassert>
#include <cstdio>
#include <initializer_list>
#include "K70Imx355Rdi.h"
#include "K70Imx355Cci.h"
#include "K70SscModule.h"
#include "K70MotionReport.h"
#include "K70TouchLatency.h"
#include "K70FodContact.h"
static int invocations;
static int invoke(unsigned h,unsigned sc,K70Files::Buf *v,unsigned n){
    using namespace K70Files;
    assert(h==7);
    if(!n){assert(sc==Listener::Init);return 0;}
    assert(n==4 && sc==Listener::Next);
    auto req=(unsigned*)v[0].data;auto rsp=(unsigned*)v[2].data;
    if(invocations++) {
        assert(req[0]==58 && !req[1] && req[2]==12);
        return -10;
    }
    assert(!req[0] && req[1]==0xffffffffu && !req[2]);
    auto packet=(unsigned*)v[3].data;
    packet[0]=4;packet[2]=2;packet[3]=4;
    rsp[0]=58;rsp[1]=8;rsp[2]=0x08010100;rsp[3]=16;
    return 0;
}
int main(){
    K70Fod::Gate g={};uint64_t elapsed=0;
    assert(!g.region(596,2758,1080,2400) && !g.region(844,3005,1440,3200));
    assert(g.accept(1,3,720,2882,1440,3200,10,elapsed)==K70Fod::Down);
    assert(g.accept(2,3,720,2882,1440,3200,12,elapsed)==K70Fod::Cancel);
    assert(g.accept(1,3,720,2882,1440,3200,13,elapsed)==K70Fod::None);
    assert(g.accept(0,0,0,0,1440,3200,15,elapsed)==K70Fod::None);
    assert(g.accept(1,1,720,2882,1440,3200,16,elapsed)==K70Fod::Down);
    assert(g.accept(0,0,0,0,1440,3200,22,elapsed)==K70Fod::Up && elapsed==6);
    assert(g.accept(1,2,720,2882,1440,3200,100,elapsed)==K70Fod::Down);
    assert(g.poll(101,false,elapsed)==K70Fod::None && g.active);
    assert(g.poll(10000000100ull,false,elapsed)==K70Fod::Cancel && elapsed==10000000000ull);
    assert(!g.active && g.blocked && !g.id && !g.start && !g.last);
    assert(g.accept(1,2,720,2882,1440,3200,10000000101ull,elapsed)==K70Fod::None);
    assert(g.accept(0,0,0,0,1440,3200,10000000102ull,elapsed)==K70Fod::None);
    assert(g.accept(1,9,720,2882,1440,3200,11000000000ull,elapsed)==K70Fod::Down);
    assert(g.poll(11000000010ull,true,elapsed)==K70Fod::Cancel);
    assert(g.accept(0,0,0,0,1440,3200,11000000011ull,elapsed)==K70Fod::None);
    assert(g.accept(1,2,720,2882,1440,3200,12000000000ull,elapsed)==K70Fod::Down);
    assert(g.accept(1,2,720,2882,1440,3200,12000000010ull,elapsed)==K70Fod::None);
    assert(g.accept(0,0,0,0,1440,3200,12000000009ull,elapsed)==K70Fod::Cancel);
    auto rates=[](unsigned spi,unsigned hz,bool selected) {
        return K70TouchTiming::Rates::select(spi,hz,selected,12000000u,15000000u);
    };
    for(unsigned selector:{0u,60u,120u}) {
        auto legacy=rates(selector,120,false);
        assert(legacy.hold==selector && legacy.spi==12000000u);
        auto independent=rates(14000000u,selector,true);
        assert(independent.hold==selector && independent.spi==14000000u);
    }
    assert(rates(14000000u,0,false).hold==120);
    assert(rates(16000000u,90,true).spi==12000000u);
    assert(rates(16000000u,90,true).hold==120);
    assert(rates(60,0,true).hold==0);
    K70TouchTiming::Record timing={50,60,10,false};
    assert(K70TouchTiming::accept(timing,10,90) && !K70TouchTiming::accept(timing,12,90));
    assert(!K70TouchTiming::accept(timing,10,59));
    timing.repeated=true;assert(!K70TouchTiming::accept(timing,10,90));
    K70TouchTiming::Durations ds={};ds.add(500000);ds.add(25100000);
    assert(ds.bins[0]==1 && ds.bins[8]==1 && ds.sum==25600 && ds.n==2);
    K70Motion::Descriptor md={};K70Motion::Payload v={};K70Motion::Stream stream={};
    assert(md.build(0) && md.data[3]==0x73 && md.data[md.n-1]==0xc0);
    assert(md.build(1) && md.data[3]==0x7a && md.build(4) && md.data[3]==0x8b && md.build(2) && md.data[3]==0x41);
    assert(md.build(3) && md.n==20 && md.data[1]==0x0c && md.data[11]==8 &&
           md.data[14]==0x0a && md.data[15]==9 && md.data[16]==1);
    K70Motion::Stream proximity={};
    int32_t contact=1;
    assert(proximity.encode(3,3,100,&contact,1,v) && v.axis[0]==1);
    assert(!proximity.encode(3,3,100,&contact,1,v));
    contact=2;assert(!proximity.encode(3,3,101,&contact,1,v));
    contact=-1;assert(!proximity.encode(3,3,101,&contact,1,v));
    contact=0;assert(!proximity.encode(3,3,101,&contact,2,v));
    assert(proximity.encode(3,3,101,&contact,1,v) && v.axis[0]==0);
    assert(!proximity.encode(2,3,102,&contact,1,v));
    assert(md.build(5) && md.n==30 && md.data[3]==0x8a && md.data[13]==0x0e &&
           md.data[19]==0x7f && md.data[22]==0x80 && md.data[25]==0x81 && !md.build(6));
    K70Motion::Stream tilt={};
    int32_t gravity[]={0,0,9807};
    assert(tilt.encode(2,5,101,gravity,3,v) && v.axis[0]==0 && v.axis[1]==0 && v.axis[2]==9000);
    assert(!tilt.encode(2,5,101,gravity,3,v));
    gravity[2]=-9807;
    assert(tilt.encode(2,5,102,gravity,3,v) && v.axis[2]==-9000);
    gravity[0]=6934;gravity[2]=6934;
    assert(tilt.encode(2,5,103,gravity,3,v) && v.axis[0]==4500 && v.axis[2]==4500);
    for(int32_t x:{0,8879,10821,2147483647,(-2147483647-1)}) {
        gravity[0]=x;gravity[2]=0;
        assert(!tilt.encode(2,5,104,gravity,3,v) && tilt.ticks==103);
    }
    assert(!tilt.encode(2,5,104,nullptr,3,v) && !tilt.encode(2,5,104,gravity,1,v));
    K70Motion::Stream light={}; int32_t lum=0;
    assert(light.encode(1,2,10,&lum,1,v) && v.axis[0]==0);
    lum=-1;assert(!light.encode(1,2,11,&lum,1,v));
    lum=100;assert(!light.encode(1,2,11,&lum,3,v));
    int32_t bounds[3]={-9807,0,9807};
    assert(!stream.encode(1,0,0,bounds,3,v) && !stream.encode(1,1,33,bounds,2,v));
    assert(stream.encode(1,0,33,bounds,3,v) && v.axis[0]==-1000 && v.axis[2]==1000);
    assert(!stream.encode(1,0,33,bounds,3,v) && stream.encode(2,0,12,bounds,3,v));
    bounds[0]=0x7fffffff;assert(!stream.encode(2,0,13,bounds,3,v));
    using namespace K70Imx;
    uint8_t val;
    for(unsigned i=0;i<=255;++i) {
        assert(enable(3,i,val)==!(i&4));
        if(!(i&4))assert(val==(i|4));
        assert(!enable(0,i,val)&&!enable(7,i,val));
    }
    Resources r={2,4,2700000,2700000,1200000,1200000,true,true,true,true};
    assert(!rails(r));
    Pipe pipe={};assert(pipe.start({},r,spec)<0 && !pipe.live);
    CciResult result={0,0,1,0x10070000,M1Done,0x355,2,true,true};
    assert(id(result));result.irq=1;assert(!id(result));
    result.irq=M1Done|M1Error;assert(!id(result));result.irq=M1Done;
    CciIdQueue cold={};assert(cold.run(0,1,26,22).rc && !cold.tainted);
    assert(CciIdQueue::sequence[0]==0x1a1 && CciIdQueue::sequence[1]==6 &&
           CciIdQueue::sequence[2]==0x16002b && CciIdQueue::sequence[3]==0x2a && CciIdQueue::sequence[4]==7);
    result.cci=1;assert(!id(result));result.cci=0;result.value=0x0356;assert(!id(result));
    assert(!buffer({1,Bytes,5,true,true},5)&&!buffer({0xff000000,Bytes-1,5,true,true},5));
    assert(!buffer({0xffff0000,Bytes,5,true,true},5)&&!buffer({0x1000,Bytes,4,true,true},5));
    // Offline register-validation cases. No DMA mapping, sensor frame or output.
    Mapped b={First+Page,Alloc,5,true,true};assert(buffer(b,5));
    assert(!buffer({First,Alloc,5,true,true},5) && !buffer({Limit-Alloc,Alloc,5,true,true},5));
    DmaLease lease={5,0x800,0x20,true,true,true,true};assert(validLease(lease,5));
    lease.expanded=false;assert(!validLease(lease,5));
    const unsigned seenAddr=unsigned(b.iova>>8);
    Edges ev={};assert(ev.accept({10,0x100,0,0x18,0,0,0,0},b,5,0)<0);
    assert(ev.accept({11,0x100,0,16,0,0,0,0},b,5,0)==0 && ev.accept({12,0x100,0,8,0,0,0,0},b,5,0)==0);
    assert(ev.accept({13,0x2000,0,0,1u<<12,0,0,0},b,5,0)==0 && !ev.dma);
    assert(ev.accept({13,0x2000,0,0,0,0x4000,seenAddr,0},b,5,0)==0 && !ev.dma);
    assert(ev.accept({14,0,0,0,0x4000,0,seenAddr,0},b,5,0)<0);
    assert(ev.accept({14,0x2000,0,0,0x4000,0,0,0},b,5,0)<0);
    assert(ev.accept({14,0x2000,0,0,0x4000,0,seenAddr,1},b,5,0)<0);
    assert(ev.accept({14,0x2000,0,0,0x4000,0x80000000,seenAddr,0},b,5,0)<0);
    assert(ev.accept({14,0x2000,0x1000,0,0x4000,0,seenAddr,0},b,5,0)<0);
    assert(ev.accept({15,0x2000,0,0,0x4000,0,seenAddr,0},b,5,0)==1);
    assert(ev.accept({16,0x2000,0,0,0x4000,0,seenAddr,0},b,5,0)<0);
    uint16_t pixels[4]={};uint8_t values[5]={0,1,128,255,0xe4};
    assert(!unpack(values,4,pixels,4));assert(unpack(values,5,pixels,4));
    assert(pixels[0]==0 && pixels[1]==5 && pixels[2]==514 && pixels[3]==1023);
    using namespace K70Files;
    Files fs={};const char key[]="/sys/devices/soc0/revision";
    Blob list[]={{key,values,5}};unsigned handle=0,actual=0,eof=0;
    assert(fs.bind(list,1,4));
    assert(!fs.stat(key,sizeof key-1));
    const char dir[]="/sys/devices/soc0";
    assert(fs.directory(dir,sizeof dir)==4 && !fs.directory("/mnt/vendor/persist/sensors/registry/registry",46));
    uint64_t dh=0;
    assert(!fs.listOpen(4,dh) && dh);
    uint8_t ent[264];assert(fs.list(dh,ent,263,false)==-22);
    assert(!fs.list(dh,ent,264,false) && !strcmp((char*)ent+4,"revision"));
    assert(!fs.list(dh,ent,264,false) && ent[260]==1);
    assert(!fs.list(dh,nullptr,0,true) && fs.list(dh,ent,264,false)==-9);
    const char bad[]="/mnt/vendor/persist/sensors/registry/registry/a..b";
    assert(!canonical(bad,sizeof bad));
    const char traversal[]="/sys/devices/soc0/../serial";
    assert(!canonical(traversal,sizeof traversal));
    assert(fs.open(key,sizeof key,"w",2,handle)<0);
    assert(!fs.open(key,sizeof key,"rb",3,handle) && handle==1);
    uint8_t buf[8]={};
    assert(!fs.seek(handle,-1,2)&&!fs.read(handle,buf,8,actual,eof)&&actual==1&&buf[0]==0xe4&&eof);
    assert(fs.seek(handle,-2,0)<0 && !fs.close(handle) && fs.close(handle)<0);
    assert(!fs.open(key,sizeof key,"r",2,handle) && handle==2);
    Listener l={};assert(!l.start(fs,4,7,8,invoke));uint8_t rx[128]={},tx[128]={};
    auto wire=[](int x){return x;};
    assert(l.step(3,rx,128,tx,128,invoke,wire)<0);
    unsigned lengths[]={9,16},modules[2]={};char name[]="apps_std";
    Buf a[]={{lengths,8},{name,9},{modules,8},{tx,16}};
    assert(!l.control(0x20200,a,4) && modules[0]==8);
    assert(!l.control(0x20200,a,4) && l.opens==2);
    unsigned closeArgs[]={8,16},zero=0;
    Buf closer[]={{closeArgs,8},{&zero,4},{tx,16}};
    assert(!l.control(0x01010200,closer,3) && l.opened && l.opens==1 && fs.find(2));
    char env[]="ADSP_LIBRARY_PATH",separator[]=";",m[]="rb";
    unsigned op[]={sizeof env,2,sizeof key,3},fd=0;
    Buf request[]={{op,sizeof op},{env,sizeof env},{separator,2},{(void*)key,sizeof key},{m,3},{&fd,4}};
    assert(!l.dispatch(4,8,0x13050100,request,6) && fd==3);
    request[3].length=8;assert(l.dispatch(4,8,0x13050100,request,6)==-22);
    uint64_t meta[12]={};unsigned lookup[]={31,sizeof key};
    Buf statCall[]={{lookup,8},{(void*)key,sizeof key},{meta,96}};
    assert(!l.dispatch(4,8,0x1f020100,statCall,3) && meta[5]==5 && meta[0]==0);
    lookup[0]=32;assert(l.dispatch(4,8,0x1f020100,statCall,3)==-95);
    assert(!l.dispatch(4,8,0x03010000,request+5,1) && !fs.find(3));
    Packet p={};uint64_t page[512]={};
    uint32_t pp[4]={};uint8_t big[1408]={},big2[1408]={};
    Buf args[]={{pp,16},{big,sizeof big},{pp,16},{big2,sizeof big2}};
    assert(p.prepare(page,0x6d0014000ull,1,1,3,Listener::Init,nullptr,0));
    assert(p.prepare(page,0x6d0014000ull,1,2,3,Listener::Next,args,4));
    assert(p.offset[0]==768 && p.offset[3]+sizeof big2<=4096 && (p.msg.ctx&3)==2);
    assert(p.finish(page,args,4));
    ++page[7];assert(!p.finish(page,args,4));
    args[3].length=1409;assert(!p.prepare(page,0x6d0014000ull,1,3,3,Listener::Next,args,4));
    assert(!l.step(4,rx,128,tx,128,invoke,wire));
    assert(l.step(4,rx,128,tx,128,invoke,wire)==-10 && !l.ready && !fs.n);
    assert(!fs.bind(list,1,4)&&fs.bind(list,1,5)&&!fs.find(2));
    ModuleOpen command={};K70Rpc::Msg frame={};
    const uint64_t q=6ull<<32;
    assert(!command.prepare(page,q+4096,q+4096,1,frame));
    assert(command.prepare(page,q+8192,q+4096,1,frame));
    assert(frame.pid==1003 && frame.handle==0 && frame.sc==0x20200 && frame.size==4096);
    assert(!strcmp((char*)&page[112],"adsp_default_listener"));
    K70Rpc::Rsp res={frame.ctx,0,1,50,2};
    assert(command.finish(page,res,1)==-11 && !command.remote);
    res.flags=0;assert(command.finish(page,res,2)==-11);
    page[128]=(uint64_t(62)<<32)|9;assert(command.finish(page,res,1)==62 && !command.remote);
    assert(!command.prepare(page,q+8192,q+4096,1,frame));
    assert(!command.registerOnce(page,1,frame));
    ModuleOpen good={};
    assert(good.prepare(page,q+8192,q+4096,1,frame));
    page[128]=9;
    assert(!good.registerOnce(page,1,frame));
    assert(!good.finish(page,res,1) && !good.registerOnce(page,2,frame));
    assert(good.registerOnce(page,1,frame) && frame.ctx!=res.ctx && !frame.sc && frame.handle==9 && frame.size==4096);
    assert(frame.addr==q+8192 && !good.registerOnce(page,1,frame));
    puts("PASS offline only: CCI identity, rail masks, VFE bounds, RAW10 scalar unpack, read-only blob lifetime and listener framing");
}
