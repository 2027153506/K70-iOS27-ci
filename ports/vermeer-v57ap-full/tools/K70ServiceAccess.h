// SPDX-License-Identifier: MIT
// Diagnostic only. Read the kernel's descriptor metadata for an allowlist of
// system daemons. Never open a file on their behalf. No pathname leaves here.
#pragma once
#include <stdint.h>
#include <string.h>
static inline unsigned k70AccessMask(const char *s) {
    static const char *roots[]={"/var/db/lockdown","/var/mobile","/var/mobile/tmp",
        "/var/mobile/Library","/var/mobile/Library/Caches","/var/mobile/Library/Preferences",
        "/var/mobile/Media","/var/mobile/Media/PhotoData",
        "/var/mobile/Library/Caches/com.apple.akd"};
    if (!s || !*s || strstr(s,"//") || strstr(s,"/..") || strstr(s,"/./"))return 0;
    if (!strncmp(s,"/private/",9))s+=8;
    unsigned mask=0;
    for(unsigned i=0;i<sizeof roots/sizeof *roots;i++) {
        size_t n=strlen(roots[i]);
        if (!strncmp(s,roots[i],n) && (!s[n] || s[n]=='/'))mask|=1u<<i;
    }
    return mask;
}
#ifdef __OBJC__
#ifdef K70_R2_SERVICES
// There may be more than one preferences daemon. Keep a bounded snapshot,
// validate the same process after reading fd flags, never retain pathnames.
typedef struct { int pid; struct timeval start; } K70Instance;
static int k70Instances(const char *name,K70Instance out[8]) {
    int mib[4]={CTL_KERN,KERN_PROC,KERN_PROC_ALL,0};
    size_t n=0;
    if(sysctl(mib,4,NULL,&n,NULL,0) || !n || n>16*1024*1024)return -1;
    n+=32*sizeof(struct kinfo_proc);
    struct kinfo_proc *list=malloc(n);
    if(!list)return -1;
    int count=0;
    if(sysctl(mib,4,list,&n,NULL,0) || n%sizeof(*list))count=-1;
    else for(size_t i=0;i<n/sizeof(*list);i++){
        const struct extern_proc *p=&list[i].kp_proc;
        if(p->p_pid<=0 || strncmp(p->p_comm,name,sizeof(p->p_comm)))continue;
        if(count==8){count=-1;break;}
        out[count++]=(K70Instance){p->p_pid,p->p_starttime};
    }
    free(list);
    return count;
}
static bool k70SameInstance(const char *name,K70Instance old){
    K70Instance tmp[8];
    int n=k70Instances(name,tmp);
    for(int k=0;k<n;k++)
        if(tmp[k].pid==old.pid && tmp[k].start.tv_sec==old.start.tv_sec &&
           tmp[k].start.tv_usec==old.start.tv_usec)return true;
    return false;
}
#endif
// XNU bsd/sys/proc_info.h. Match the checked arm64 layout without depending
// on private SDK header availability. Reject all sizes except the exact ABI.
static void k70AccessOnce(void) {
    typedef struct {int32_t n;uint32_t kind;} Entry;
    typedef struct {uint32_t flags;uint8_t rest[172];char path[1024];} Info;
    _Static_assert(sizeof(Entry)==8 && sizeof(Info)==1200 && __builtin_offsetof(Info,path)==176,"proc_info ABI");
    int (*list)(int,int,uint64_t,void*,int)=dlsym(RTLD_DEFAULT,"proc_pidinfo");
    int (*info)(int,int,int,void*,int)=dlsym(RTLD_DEFAULT,"proc_pidfdinfo");
    if(!list || !info){printf("FXACCESS available=0\n");return;}
    static const char *daemons[]={"akd","appstored","lockdownd","assetsd","photolibraryd","cfprefsd","SpringBoard","installd","fairplayd.H2"};
    for(unsigned i=0;i<sizeof daemons/sizeof *daemons;i++){
        const char *name=daemons[i];
#ifdef K70_R2_SERVICES
        K70Instance instances[8];
        int matches=k70Instances(name,instances);
        if(matches<0 || !strcmp(name,"cfprefsd") || !strcmp(name,"fairplayd.H2"))
            printf("FXSERVICE_COUNT process=%s instances=%d ms=%llu\n",name,matches,(unsigned long long)(now()*1000));
        for(int k=0;k<matches;k++) {
        int pid=instances[k].pid;
#else
        int pid=findProcPid(name);
        if(pid<=0)continue;
#endif
        Entry entries[256]={0};
        errno=0;
        int n=list(pid,1,0,entries,sizeof entries);
        int err=n<=0?errno:0;
        if(n<0 || n>(int)sizeof entries || n%sizeof(Entry))n=0;
        unsigned readMask=0,writeMask=0,seen=0,skip=0;
        for(unsigned j=0;j<(unsigned)n/sizeof(Entry);++j){
            if(entries[j].kind!=1 || entries[j].n<0)continue;
            Info v={0};
            if(info(pid,entries[j].n,2,&v,sizeof v)!=(int)sizeof v || !memchr(v.path,0,sizeof v.path)) {
                ++skip;continue;
            }
            ++seen;
            unsigned mask=k70AccessMask(v.path);
            if(v.flags&1)readMask|=mask;
            if(v.flags&2)writeMask|=mask;
            memset(&v,0,sizeof v);
        }
#ifdef K70_R2_SERVICES
        if(!k70SameInstance(name,instances[k]))continue;
#else
        if(findProcPid(name)!=pid)continue;
#endif
        printf("FXACCESS proc=%s pid=%d vnode=%u skip=%u limit=%d err=%d open_read=0x%x open_write=0x%x\n",
            name,pid,seen,skip,n==(int)sizeof entries,err,readMask,writeMask);
#ifdef K70_R2_SERVICES
        }
#endif
    }
}
#endif
