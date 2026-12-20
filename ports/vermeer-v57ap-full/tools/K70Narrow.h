// SPDX-License-Identifier: MIT
// Two verified directories only. No ownership change, no recursive traversal.
// A pre-existing receipt makes a subsequent apply fail closed. Rollback is opt-in.
#pragma once
#include "K70DirPolicy.h"
#include <stdio.h>
typedef struct {
    uint64_t magic,ino,birth_sec,birth_nsec;
    uint32_t index,uid,gid,mode;
} K70Meta;
static int k70MetaRoot=-1;
// dirs_cleaner re-creates mobile/tmp. Its receipt must be bound to this
// boot's inode and birth time; never apply a stale name-based backup.
static char k70Names[2][112];
static const char *k70ReceiptName(unsigned i) {
    if(i!=2 && i!=4)return NULL;
    const char *s=k70Names[i/2-1];
    return s[0]?s:NULL;
}
static inline K70Meta k70Meta(unsigned i,const struct stat *s) {
    K70Meta m={0x4b37305232313034ull,(uint64_t)s->st_ino,(uint64_t)s->st_birthtimespec.tv_sec,
        (uint64_t)s->st_birthtimespec.tv_nsec,i,s->st_uid,s->st_gid,(uint32_t)(s->st_mode&07777)};
    return m;
}
static int k70Save(unsigned i,const struct stat *s){
    if(k70MetaRoot<0 || !k70ReceiptName(i) || s->st_uid!=501 || s->st_gid!=501 ||
        (s->st_mode&07777)!=0755 || s->st_flags)return -1;
    K70Meta m=k70Meta(i,s),check={0};
    char exact[112];
    snprintf(exact,sizeof exact,"d%u-%llu-%llu-%09llu.meta",i,m.ino,m.birth_sec,m.birth_nsec);
    if(strcmp(exact,k70ReceiptName(i)))return -1;
    int fd=openat(k70MetaRoot,k70ReceiptName(i),O_RDWR|O_NOFOLLOW|O_CREAT|O_EXCL|O_CLOEXEC,0600);
    if(fd<0){printf("FXDIR save_open idx=%u error=%d\n",i,errno);return -1;}
    struct stat st;
    int ok=write(fd,&m,sizeof m)==sizeof m && fsync(fd)==0 && fstat(fd,&st)==0 && S_ISREG(st.st_mode)
       && !st.st_uid && st.st_nlink==1 && (st.st_mode&0777)==0600 && st.st_size==sizeof m
       && pread(fd,&check,sizeof m,0)==sizeof m && !memcmp(&m,&check,sizeof m);
    if(close(fd)!=0)ok=0;
    if(ok)ok=fsync(k70MetaRoot)==0;
    if(!ok)printf("FXDIR private save_error=%d idx=%u\n",errno,i);
    printf("FXDIR receipt idx=%u saved=%d ino=%llu birth=%llu.%09llu uid=%u gid=%u mode=%04o\n",
           i,ok,m.ino,m.birth_sec,m.birth_nsec,m.uid,m.gid,m.mode);
    return ok?0:-1;
}
static int k70Restore(int root,unsigned i) {
    K70Meta m={0};struct stat st;
    int ok=0,fd=-1;
    {
    if(k70MetaRoot<0 || !k70ReceiptName(i))return -1;
    fd=openat(k70MetaRoot,k70ReceiptName(i),O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if(fd<0)return -1;
    ok=fstat(fd,&st)==0 && S_ISREG(st.st_mode) && !st.st_uid && st.st_nlink==1 &&
       (st.st_mode&07777)==0600 && st.st_size==sizeof m && read(fd,&m,sizeof m)==sizeof m;
    close(fd);
    }
    if(!ok || m.mode!=0755 || m.index!=i || m.uid!=501 || m.gid!=501)return -1;
    fd=k70OpenDir(root,k70Dirs[i].name);if(fd<0)return -1;
    ok=0;
    if(!fstat(fd,&st) && !st.st_flags && (st.st_mode&07777)==0700) {
        K70Meta current=k70Meta(i,&st);current.mode=0755;
        if(!memcmp(&current,&m,sizeof m) && !fchmod(fd,0755) && !fstat(fd,&st)) {
            current=k70Meta(i,&st);ok=!memcmp(&current,&m,sizeof m);
        }
    }
    close(fd);return ok?0:-1;
}
// A root-owned private receipt directory on the same volume. No chown,
// recursion or permission changes to any parent. Reopen by descriptor and
// pin the directory identity before committing any of the two changes.
static int k70SelectFolder(int root,int rollback) {
    static const char name[]=".k70-r2-1149-receipts";
    struct stat base;
    if(geteuid()!=0 || fstat(root,&base) || !S_ISDIR(base.st_mode) || (base.st_mode&0022))return -1;
    for(unsigned i=2;i<=4;i+=2) {
        K70Receipt r;
        enum K70PathState state=k70Directory(root,i,k70Dirs[i].name,&r,false,NULL,fchmod,fstat);
        if((state!=K70Correct && state!=K70WouldChange) || r.old.st_flags ||
           r.old.st_dev!=base.st_dev || !r.old.st_ino || !r.old.st_birthtimespec.tv_sec)return -1;
        K70Meta m=k70Meta(i,&r.old);
        int n=snprintf(k70Names[i/2-1],sizeof k70Names[0],"d%u-%llu-%llu-%09llu.meta",i,
                       m.ino,m.birth_sec,m.birth_nsec);
        if(n<0 || n>=(int)sizeof k70Names[0])return -1;
        printf("FXDIR current idx=%u ino=%llu birth=%llu.%09llu state=%d\n",i,m.ino,m.birth_sec,m.birth_nsec,state);
    }
    if(!rollback && mkdirat(root,name,0700) && errno!=EEXIST){
        printf("FXDIR private mkdir_error=%d\n",errno);return -1;
    }
    struct stat st={0},again={0};
    int fd=k70OpenDir(root,name);
    if(fd<0){printf("FXDIR private open_error=%d\n",errno);return -1;}
    int ok=!fstat(fd,&st) && S_ISDIR(st.st_mode) && !st.st_uid && (st.st_mode&07777)==0700 &&
        !st.st_flags && base.st_dev==st.st_dev && !fstatat(root,name,&again,AT_SYMLINK_NOFOLLOW) &&
        k70SameDir(&st,&again) && (rollback || fsync(root)==0);
    printf("FXDIR private owner=%u mode=%04o usable=%d error=%d\n",st.st_uid,st.st_mode&07777,ok,ok?0:errno);
    if(!ok){close(fd);return -1;}
    return fd;
}
static void k70Reconcile(int rollback) {
    int root=open("/private/var",O_RDONLY|O_NOFOLLOW|O_DIRECTORY|O_CLOEXEC);
    if(root<0)return;
    struct stat base;
    if(!fstat(root,&base))printf("FXDIR base owner=%u mode=%04o euid=%u\n",base.st_uid,base.st_mode&07777,geteuid());
    k70MetaRoot=k70SelectFolder(root,rollback);
    if(k70MetaRoot==-1) {
        printf("FXDIR protected_receipt_directory_unavailable=1\n");
    } else {
        unsigned touched[2]={0},n=0,failed=0;
        for(unsigned i=2;i<=4;i+=2) {
            K70Receipt receipt;
            if(rollback){
                enum K70PathState old=k70Directory(root,i,k70Dirs[i].name,&receipt,false,NULL,fchmod,fstat);
                int rc=old==K70WouldChange?0:k70Restore(root,i);
                printf("FXDIR rollback idx=%u rc=%d already=%d\n",i,rc,old==K70WouldChange);continue;
            }
            enum K70PathState state=k70Directory(root,i,k70Dirs[i].name,&receipt,true,k70Save,fchmod,fstat);
            printf("FXDIR apply idx=%u state=%d err=%d\n",i,state,receipt.error);
            if(state==K70Changed)touched[n++]=i;
            else if(state!=K70Correct){
                failed=1;
                if(state==K70Failed && receipt.error==ESTALE)printf("FXDIR check idx=%u rollback=%d\n",i,k70Restore(root,i));
                break;
            }
        }
        if(!rollback && !failed) {
            for(unsigned i=2;i<=4;i+=2){
                K70Receipt r;
                enum K70PathState st=k70Directory(root,i,k70Dirs[i].name,&r,true,k70Save,fchmod,fstat);
                printf("FXDIR second idx=%u state=%d err=%d\n",i,st,r.error);
                if(st!=K70Correct)failed=1;
            }
        }
        if(!rollback && failed)while(n>0){unsigned i=touched[--n];printf("FXDIR undo idx=%u rc=%d\n",i,k70Restore(root,i));}
    }
    if(k70MetaRoot>=0)close(k70MetaRoot);
    k70MetaRoot=-1;close(root);
}
