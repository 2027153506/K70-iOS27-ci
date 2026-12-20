// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only image of selected, byte-verified ODM / vendor / soc0 files.
// All access serialized by a single listener worker. No host pathname lookup.
#pragma once
#include <stdint.h>
#include <string.h>
namespace K70Files {
struct Blob {const char *name;const uint8_t *data;unsigned length;};
struct Cursor {const Blob *file;unsigned handle,position;};
inline bool canonical(const char *p,unsigned n) {
    if(!p || !n || n>200 || p[n-1] || p[0]!='/')return false;
    if(n==sizeof("/vendor/etc/sensors/sns_reg_config") && !memcmp(p,"/vendor/etc/sensors/sns_reg_config",n))return true;
    unsigned begin=0;
    const char *prefixes[]={"/odm/etc/sensors/config/","/vendor/etc/sensors/config/","/sys/devices/soc0/","/mnt/vendor/persist/sensors/registry/registry/"};for(const char *prefix:prefixes) {
        unsigned len=(unsigned)strlen(prefix);
        if(n>len+1 && !memcmp(p,prefix,len)){begin=len;break;}
    }
    if(!begin || p[begin]=='.')return false;
    for(unsigned i=begin+1;i<n;i++)if(p[i]=='.' && p[i-1]=='.')return false;
    for(unsigned i=begin;i<n-1;++i) {
        char c=p[i];
        if(!((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-'||c=='.'))return false;
    }
    return true;
}
struct Files {
    const Blob *files;
    unsigned n,epoch,serial;
    Cursor slots[16];
    struct Listing {uint64_t cookie;unsigned directory,cursor;};
    Listing listings[4];
    unsigned nextListing;
    static const char *directoryName(unsigned d){
        switch(d){
        case 1:return "/mnt/vendor/persist/sensors/registry/registry";
        case 2:return "/vendor/etc/sensors/config";
        case 3:return "/odm/etc/sensors/config";
        case 4:return "/sys/devices/soc0";
        default:return nullptr;
        }
    }
    const char *child(unsigned d,unsigned idx) const {
        const char *dir=directoryName(d);
        if(!dir || idx>=n)return nullptr;
        unsigned len=(unsigned)strlen(dir);
        auto path=files[idx].name;
        return strlen(path)>len+1 && !memcmp(path,dir,len) && path[len]=='/'?path+len+1:nullptr;
    }
    unsigned directory(const char *p,unsigned bytes) const {
        if(!p || !bytes || p[bytes-1])return 0;
        for(unsigned d=1;d<=4;d++){
            auto key=directoryName(d);unsigned len=(unsigned)strlen(key);
            if((bytes==len+1 || (bytes==len+2 && p[len]=='/')) && !memcmp(p,key,len))
                for(unsigned i=0;i<n;i++)if(child(d,i))return d;
        }
        return 0;
    }
    int listOpen(unsigned d,uint64_t &cookie){
        if(!d || !directoryName(d))return -2;
        if(nextListing==0xffffffff)return -75;
        for(auto &v:listings)if(!v.cookie){
            cookie=(uint64_t(epoch)<<32)|++nextListing;v={cookie,d,0};return 0;
        }
        return -24;
    }
    int list(uint64_t h,uint8_t *out,unsigned len,bool close){
        if(!h || (h>>32)!=epoch)return -9;
        for(auto &v:listings)if(v.cookie==h){
            if(close){v={};return 0;}
            if(!out || len!=264)return -22;
            memset(out,0,len);
            while(v.cursor<n){
                unsigned i=v.cursor++;auto name=child(v.directory,i);
                if(!name)continue;
                unsigned ino=i+1;memcpy(out,&ino,4);memcpy(out+4,name,strlen(name)+1);return 0;
            }
            unsigned eof=1;memcpy(out+260,&eof,4);return 0;
        }
        return -9;
    }
    bool bind(const Blob *verified,unsigned count,unsigned gen) {
        if(!verified || !count || count>256 || !gen || gen<=epoch)return false;
        for(unsigned i=0;i<count;++i) {
            auto &b=verified[i];
            if(!b.name || !b.data || !b.length || b.length>1024*1024 ||
               !canonical(b.name,(unsigned)strlen(b.name)+1))return false;
            for(unsigned j=0;j<i;++j)if(!strcmp(b.name,verified[j].name))return false;
        }
        memset(slots,0,sizeof slots);memset(listings,0,sizeof listings);files=verified;n=count;epoch=gen;return true;
    }
    void down(){memset(slots,0,sizeof slots);memset(listings,0,sizeof listings);files=nullptr;n=0;}
    Cursor *find(unsigned handle){
        for(auto &s:slots)if(s.file && s.handle==handle)return &s;
        return nullptr;
    }
    const Blob *stat(const char *p,unsigned len) const {
        if(canonical(p,len))for(unsigned i=0;i<n;++i)if(!strcmp(p,files[i].name))return files+i;
        return nullptr;
    }
    int open(const char *p,unsigned len,const char *mode,unsigned m,unsigned &h) {
        h=0;
        if(!mode || !((m==2 && !memcmp(mode,"r",2))||(m==3 && !memcmp(mode,"rb",3))))return -30;
        auto b=stat(p,len);if(!b)return -2;
        if(serial>=0x7ffffffe)return -75;
        for(auto &s:slots)if(!s.file){h=++serial;s={b,h,0};return 0;}
        return -24;
    }
    int close(unsigned h){auto s=find(h);if(!s)return -9;*s={};return 0;}
    int seek(unsigned h,int32_t off,unsigned whence){
        auto s=find(h);if(!s)return -9;
        if(whence>2)return -22;
        int64_t pos=int64_t(whence==0?0:whence==1?s->position:s->file->length)+off;
        if(pos<0 || pos>s->file->length)return -22;
        s->position=unsigned(pos);return 0;
    }
    int line(unsigned h,uint8_t *buf,unsigned len,unsigned &eof){
        auto s=find(h);if(!s)return -9;
        if(!buf || len<2 || len>65536)return -22;
        memset(buf,0,len);eof=s->position==s->file->length;
        for(unsigned i=0;i+1<len && s->position<s->file->length;i++) {
            buf[i]=s->file->data[s->position++];
            if(buf[i]=='\n')break;
        }
        return 0;
    }
    int read(unsigned h,uint8_t *buf,unsigned len,unsigned &count,unsigned &eof){
        count=eof=0;
        auto s=find(h);if(!s)return -9;
        if(!buf || len>65536)return -22;
        unsigned remain=s->file->length-s->position;
        count=len<remain?len:remain;
        memset(buf,0,len);memcpy(buf,s->file->data+s->position,count);
        s->position+=count;eof=count<len;
        return 0;
    }
};
// The driver supplies a transport for verified handles. The inner reverse-call
// context is distinct from the outer FastRPC context. Never invent a DSP handle.
struct Buf {void *data;uint32_t length;};
inline bool cstr(Buf b){
    if(!b.data || b.length<1 || b.length>201 || ((char*)b.data)[b.length-1])return false;
    for(unsigned i=0;i+1<b.length;i++)if(!((char*)b.data)[i])return false;
    return true;
}
inline bool eq(Buf b,const char *literal){
    return b.data && b.length==strlen(literal)+1 && !memcmp(b.data,literal,b.length);
}
inline const char *scope(Buf b) {
    if(!cstr(b))return "invalid";
    const char *known[]={"apps_std","apps_mem","apps_log","apps_std_skel","ADSP_LIBRARY_PATH",
        "DSP_LIBRARY_PATH","SNS_REG_CONFIG","ADSP_AVS_CFG_PATH","sns_reg_config","/vendor/etc/sensors/sns_reg_config",
        "/mnt/vendor/persist/sensors/registry","/mnt/vendor/persist/sensors/registry/registry",
        "/mnt/vendor/persist/sensors","/persist/sensors/registry","/odm/etc/sensors/config",
        "/vendor/etc/sensors/config","/vendor/etc/sensors","/sys/devices/soc0","/vendor/lib/rfsa/adsp","/dsp"};
    if(b.length==1)return "empty";
    for(auto a:known)if(eq(b,a))return a;
    static constexpr char regPrefix[]="/mnt/vendor/persist/sensors/registry/registry/";
    if(b.length>sizeof regPrefix && !memcmp(b.data,regPrefix,sizeof regPrefix-1))return "registry_entry";
    if(b.length>20 && !memcmp(b.data,"/mnt/vendor/persist/",20))return "persist_other";
    if(b.length>13 && !memcmp(b.data,"/sys/devices/",13))return "sys_other";
    if(b.length>=6 && !memcmp((char*)b.data+b.length-6,".farf",6))return "farf";
    return ((char*)b.data)[0]=='/'?"absolute_other":"relative_other";
}
struct Listener {
    Files *files;
    uint32_t channelEpoch,listenerHandle,appsHandle;
    int32_t previous;
    unsigned context;
    bool ready;
    static constexpr unsigned Init=0x03000000,Next=0x04020200;
    int start(Files &fs,unsigned e,unsigned listener,unsigned apps,
              int (*invoke)(unsigned,unsigned,Buf*,unsigned)) {
        ready=false;
        if(!e || !fs.n || fs.epoch!=e || !listener || !apps || !invoke)return -22;
        int rc=invoke(listener,Init,nullptr,0);
        if(rc)return rc;
        files=&fs;channelEpoch=e;listenerHandle=listener;appsHandle=apps;
        ready=true;opened=false;opens=0;context=0;output=0;previous=-1;return 0;
    }
    void cancel(){ready=false;if(files)files->down();}
    int dispatch(unsigned e,unsigned h,unsigned sc,Buf *a,unsigned total) {
        if(!ready || !files || !files->n || e!=channelEpoch || files->epoch!=e || h!=appsHandle || !a)return -9;
        unsigned in=(sc>>16)&255,out=(sc>>8)&255;
        if((sc&0xe00000ff) || in+out!=total || !in || total>6)return -22;
        for(unsigned j=0;j<total;++j)if(!a[j].data || a[j].length>65536)return -22;
        uint32_t p[4]={};if(a[0].length>16)return -22;
        memcpy(p,a[0].data,a[0].length);
        auto word=[](Buf b,unsigned x){memcpy(b.data,&x,4);};
        switch(sc){
        case 0x13050100:{
            if(a[0].length!=16 || a[5].length!=4)return -22;
            for(unsigned i=0;i<4;i++)if(a[i+1].length!=p[i] || !cstr(a[i+1]))return -22;
            category=scope(a[3]);env=scope(a[1]);nameBytes=p[2];
            if(!eq(a[2],";") && !eq(a[2],":"))return -22;
            if(!eq(a[1],"ADSP_LIBRARY_PATH") && !eq(a[1],"DSP_LIBRARY_PATH"))return -95;
            // Never evaluate an environment variable or resolve arbitrary basenames.
            const char *path=(const char*)a[3].data;
            if(eq(a[3],"sns_reg_config"))path="/vendor/etc/sensors/sns_reg_config";
            unsigned fd=0;
            int rc=files->open(path,(unsigned)strlen(path)+1,(const char*)a[4].data,p[3],fd);
            word(a[5],fd);return rc;}
        case 0x1f020100:{
            submethod=p[0];
            if(p[0]!=31)return -95;
            if(a[0].length!=8 || a[1].length!=p[1] || !cstr(a[1]) || a[2].length!=96)return -22;
            category=scope(a[1]);nameBytes=p[1];
            // Metadata describes the listener's immutable archive only. No Android
            // calibration directory or mutable file is synthesized.
            auto file=files->stat((const char*)a[1].data,p[1]);
            unsigned d=files->directory((const char*)a[1].data,p[1]);
            if(!file && !d)return -2;
            uint64_t v[12]={};
            if(file){
                if(strcmp(category,"registry_entry"))category=file->name;
                v[2]=uint64_t(file-files->files)+1;v[3]=(1ull<<32)|0100444u;v[5]=file->length;
            }else{
                v[2]=0x10000+d;v[3]=(2ull<<32)|0040555u;
            }
            memcpy(a[2].data,v,sizeof v);return 0;}
        case 0x14010200:{
            if(a[0].length!=8 || a[1].length!=4 || a[2].length!=p[1])return -22;
            unsigned eof=0;
            int rc=files->line(p[0],(uint8_t*)a[2].data,p[1],eof);word(a[1],eof);return rc;}
        case 0x1a020100:{
            if(a[0].length!=4 || a[1].length!=p[0] || !cstr(a[1]) || a[2].length!=8)return -22;
            category=scope(a[1]);nameBytes=p[0];
            uint64_t handle=0;
            int rc=files->listOpen(files->directory((const char*)a[1].data,p[0]),handle);
            memcpy(a[2].data,&handle,8);return rc;}
        case 0x1b010000:case 0x1c010100:{
            if(a[0].length!=8)return -22;
            uint64_t directoryHandle;memcpy(&directoryHandle,a[0].data,8);
            if(sc==0x1b010000)return files->list(directoryHandle,nullptr,0,true);
            return files->list(directoryHandle,(uint8_t*)a[1].data,a[1].length,false);}
        case 0x0a010100:{
            if(a[0].length!=4 || a[1].length!=8)return -22;
            auto f=files->find(p[0]);if(!f)return -9;
            uint64_t len=f->file->length;memcpy(a[1].data,&len,8);return 0;}
        case 0x0b010000:return a[0].length==4?files->seek(p[0],0,0):-22;
        case 0x00030100:{
            category=scope(a[1]);nameBytes=a[1].length;
            if(a[0].length!=8 || a[1].length!=p[0] || a[2].length!=p[1] || a[3].length!=4)return -22;
            unsigned fd;
            int rc=files->open((const char*)a[1].data,p[0],(const char*)a[2].data,p[1],fd);
            word(a[3],fd);return rc;}
        case 0x03010000: return a[0].length==4?files->close(p[0]):-22;
        case 0x04010200:{
            if(a[0].length!=8 || a[1].length!=8 || a[2].length!=p[1])return -22;
            unsigned actual,eof;
            int rc=files->read(p[0],(uint8_t*)a[2].data,p[1],actual,eof);
            returned=actual;wanted=p[1];word(a[1],actual);memcpy((uint8_t*)a[1].data+4,&eof,4);return rc;}
        case 0x08010100:{
            if(a[0].length!=4 || a[1].length!=4)return -22;
            auto f=files->find(p[0]);if(!f)return -9;word(a[1],f->position);return 0;}
        case 0x09010000:return a[0].length==12?files->seek(p[0],(int32_t)p[1],p[2]):-22;
        default:return -95;
        }
    }
    unsigned output=0,remote=0,method=0,requested=0;
    bool opened=false;
    unsigned opens=0,submethod=0,nameBytes=0,returned=0,wanted=0;
    const char *category,*env;
    // Handle zero is apps_remotectl. Issue only a local, per-session apps_std handle.
    int control(unsigned sc,Buf *a,unsigned count) {
        if(sc==0x20200 && count==4 && a[0].length==8 && a[2].length==8){
            unsigned input[2];memcpy(input,a[0].data,8);
            if(input[0]!=a[1].length || input[1]!=a[3].length)return -22;
            category=scope(a[1]);nameBytes=a[1].length;
            if(!eq(a[1],"apps_std") || opens>=64)return -95;
            ++opens;
            memcpy(a[2].data,&appsHandle,4);opened=true;return 0;
        }
        if(sc==0x01010200 && count==3 && a[0].length==8 && a[1].length==4){
            unsigned input[2];memcpy(input,a[0].data,8);
            if(input[0]!=appsHandle || input[1]!=a[2].length || !opened)return -9;
            if(!opens)return -9;
            if(--opens)return 0;
            for(auto &slot:files->slots)slot={};
            for(auto &list:files->listings)list={};
            opened=false;return 0;
        }
        return -95;
    }
    // One next2 call per turn. The caller owns two disjoint arrays until cancel/drain.
    // Only transport errors terminate the loop. Reverse method errors are reported
    // with the original request context on the next iteration.
    int step(unsigned gen,uint8_t *rx,unsigned bytes,uint8_t *tx,unsigned capacity,
             int (*invoke)(unsigned,unsigned,Buf*,unsigned),int (*wireError)(int)) {
        if(!ready || gen!=channelEpoch || !rx || !tx || !invoke || !wireError ||
            bytes>65536 || bytes<16 || capacity<16 || capacity>65536 || output>capacity ||
            ((uintptr_t)rx<(uintptr_t)tx+capacity && (uintptr_t)tx<(uintptr_t)rx+bytes))return -22;
        unsigned req[4]={context,(unsigned)previous,output,bytes},rsp[4]={};
        Buf v[]={{req,16},{tx,output},{rsp,16},{rx,bytes}};
        int rc=invoke(listenerHandle,Next,v,4);
        output=0;
        if(rc || gen!=files->epoch || !files->n) {cancel();return rc?rc:-9;}
        context=rsp[0];
        auto reject=[&](int err){previous=wireError(err);if(!previous)previous=-1;output=0;return 0;};
        unsigned sc=rsp[2],length=rsp[3];
        unsigned in=(sc>>16)&255,out=(sc>>8)&255;
        category="none";env="none";nameBytes=submethod=returned=wanted=0;
        remote=rsp[1];method=sc;requested=length;
        if((remote && (remote!=appsHandle || !opened)) || (sc&0xe00000ff) || !in || in+out>6 || length>bytes)return reject(-95);
        unsigned i=0,j=0;Buf args[6]={};
        memset(tx,0,capacity);
        for(unsigned k=0;k<in+out;k++) {
            if(i>length || length-i<4)return reject(-22);
            uint32_t n=0;memcpy(&n,rx+i,4);i+=4;
            if(!n && k<in)return reject(-22);
            if(k<in) {
                i=(i+7)&~7u;
                if(i>length || n>length-i)return reject(-22);
                args[k]={rx+i,n};i+=n;
            } else {
                if(j>capacity || capacity-j<4)return reject(-22);
                memcpy(tx+j,&n,4);j+=4;if(n)j=(j+7)&~7u;
                if(j>capacity || n>capacity-j)return reject(-22);
                args[k]={tx+j,n};j+=n;
            }
        }
        if(i!=length)return reject(-22);
        rc=remote?dispatch(gen,remote,sc,args,in+out):control(sc,args,in+out);
        if(rc)return reject(rc);
        output=j;previous=0;return 0;
    }
};
}
