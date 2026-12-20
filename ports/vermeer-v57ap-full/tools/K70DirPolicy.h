// SPDX-License-Identifier: MIT
// Runtime operates below /private/var. No pathname writes or symlink traversal.
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
typedef struct {const char *name; uid_t uid; gid_t gid; mode_t mode; bool narrow;} K70Dir;
static const K70Dir k70Dirs[] = {
    {"db/lockdown",213,213,0700,false},
    {"mobile",501,501,0711,false},
    {"mobile/tmp",501,501,0700,true},
    {"mobile/Library",501,501,0711,false},
    {"mobile/Library/Caches",501,501,0700,true},
    {"mobile/Library/Preferences",501,501,0755,false},
    {"mobile/Media",501,501,0750,false},
    {"mobile/Media/PhotoData",501,501,0750,false}
};
enum K70PathState {K70Missing,K70Unexpected,K70Correct,K70Failed,K70Changed,K70WouldChange,K70States};
typedef struct {struct stat old,after; int error;} K70Receipt;
static inline int k70OpenDir(int root, const char *relative) {
    char path[96];
    if (!relative || !*relative || strlen(relative)>=sizeof(path) || *relative=='/') {errno=EINVAL;return -1;}
    memcpy(path,relative,strlen(relative)+1);
    int fd=dup(root);
    char *next=path;
    while (fd>=0 && next) {
        char *part=strsep(&next,"/");
        if (!part[0] || !strcmp(part,".") || !strcmp(part,"..")) {close(fd);errno=EINVAL;return -1;}
        int child=openat(fd,part,O_NOFOLLOW|O_DIRECTORY|O_RDONLY|O_CLOEXEC);
        int e=errno;close(fd);fd=child;errno=e;
    }
    return fd;
}
static inline bool k70SameDir(const struct stat *a,const struct stat *b) {
    return a->st_dev==b->st_dev && a->st_ino==b->st_ino && S_ISDIR(b->st_mode)
        && a->st_uid==b->st_uid && a->st_gid==b->st_gid;
}
static inline enum K70PathState k70Directory(int root, unsigned i, const char *path, K70Receipt *r,
        bool apply, int (*save)(unsigned,const struct stat *), int (*setmode)(int,mode_t),
        int (*statfd)(int,struct stat *)) {
    memset(r,0,sizeof(*r));
    if (i>=sizeof(k70Dirs)/sizeof(*k70Dirs) || !path || strcmp(path,k70Dirs[i].name)) return K70Unexpected;
    const K70Dir *d=&k70Dirs[i];
    int fd=k70OpenDir(root,path);
    if (fd<0) {r->error=errno;return errno==ENOENT?K70Missing:
        (errno==ENOTDIR || errno==ELOOP)?K70Unexpected:K70Failed;}
    enum K70PathState state=K70Failed;
    struct stat check;
    if (statfd(fd,&r->old)<0) r->error=errno;
    else if (!S_ISDIR(r->old.st_mode) || r->old.st_uid!=d->uid || r->old.st_gid!=d->gid) state=K70Unexpected;
    else if ((r->old.st_mode&07777)==d->mode) state=K70Correct;
    else if (!d->narrow || (r->old.st_mode&07777)!=0755) state=K70Unexpected;
    else if (!apply) state=K70WouldChange;
    else if (!save || save(i,&r->old)!=0) r->error=EIO;
    else if (statfd(fd,&check)<0 || !k70SameDir(&r->old,&check) || check.st_mode!=r->old.st_mode) r->error=ESTALE;
    else if (setmode(fd,d->mode)<0) r->error=errno;
    else if (statfd(fd,&r->after)<0) r->error=errno;
    else {
        int again=k70OpenDir(root,path);
        if (again>=0 && statfd(again,&check)==0 && k70SameDir(&r->old,&r->after)
            && k70SameDir(&r->old,&check) && (check.st_mode&07777)==d->mode && check.st_mode==r->after.st_mode)
            state=K70Changed;
        else r->error=ESTALE;
        if (again>=0) close(again);
    }
    close(fd);return state;
}
