// SPDX-License-Identifier: BSD-3-Clause
// Included only in paired, timed USB trials. No command accepts a path or data.
// Store three snapshots of counters so a later CDC boot can observe the native
// port. Neither controller accepts nor transmits these records as commands.
#include <stdint.h>

enum { D6_Check = 1, D6_Native = 2, D6_Samples = 3, D6_Width = 60 };
struct k70_d6_record {
    uint32_t magic, version;
    uint64_t build;
    uint32_t role, count;
    uint32_t sample[D6_Samples][D6_Width];
    uint32_t bytes, checksum;
};
_Static_assert(sizeof(struct k70_d6_record) == 752, "unexpected D6 serialization");
static uint32_t k70_d6_integrity(const struct k70_d6_record *r)
{
    // Transfer corruption check, never an authentication or trust decision.
    const unsigned char *p = (const unsigned char *)r;
    uint32_t hash = 2166136261u;
    for (unsigned i = 0; i < __builtin_offsetof(struct k70_d6_record, checksum); i++)
        hash = (hash ^ p[i]) * 16777619u;
    return hash;
}
static bool k70_d6_valid(const struct k70_d6_record *r, unsigned role)
{
    return (role == D6_Check || role == D6_Native) && r->role == role &&
        r->version == 5 && r->magic == 0x3644374bu && r->build == K70_D6_NUMBER &&
        r->count == D6_Samples && r->bytes == sizeof(*r) && r->checksum == k70_d6_integrity(r);
}
#ifndef K70_D6_FORMAT_TEST
#include <sys/proc.h>
#include <sys/mount.h>
#include <sys/fcntl.h>
#include <sys/errno.h>
#include <sys/uio.h>
#include <sys/vnode.h>
#include <sys/kauth.h>

extern volatile uint32_t native_usb_stats[54];
extern void k70_usb_sample(uint32_t *, unsigned);
// The Data mount is checked by the board before launchd starts; /var/tmp
// is normally cleared later. Never create a directory or alter permissions.
#define K70_D6_LOG_DIR "/private/var/tmp"
static const char k70_d6_check_path[] = K70_D6_LOG_DIR "/.K70D6-" K70_D6_STAMP "-c.bin";
static const char k70_d6_native_path[] = K70_D6_LOG_DIR "/.K70D6-" K70_D6_STAMP "-d.bin";

static bool k70_d6_healthy(void)
{
    return k70_usb_return_armed() && native_battery_stats[0] == 4 &&
        native_battery_stats[4] > 0 && native_battery_stats[4] < 4200 &&
        native_thermal_info[0] == 2 && native_qrtr_stats[11] < 2 &&
        __atomic_load_n(&sheng_thermal_pressure_level, __ATOMIC_ACQUIRE) < 2 && !k70_usb_dma_fault();
}
static int k70_d6_permissions(vnode_t vp, vfs_context_t ctx, bool dir, uint64_t size)
{
    struct vnode_attr a = {0};
    VATTR_INIT(&a);
    VATTR_WANTED(&a, va_uid);
    VATTR_WANTED(&a, va_gid);
    VATTR_WANTED(&a, va_mode);
    if (!dir) {
        VATTR_WANTED(&a, va_nlink);
        VATTR_WANTED(&a, va_data_size);
    }
    if ((dir ? !vnode_isdir(vp) : !vnode_isreg(vp)) || vnode_vfsisrdonly(vp)) return EPERM;
    int err = vnode_getattr(vp, &a, ctx);
    if (err) return err;
    if (!VATTR_IS_SUPPORTED(&a, va_uid) || !VATTR_IS_SUPPORTED(&a, va_gid) ||
        !VATTR_IS_SUPPORTED(&a, va_mode) || a.va_uid || a.va_gid ||
        (a.va_mode & 07777) != (dir ? 01777 : 0600)) {
        if (dir) printf("[k70-d6rec] dir policy refused uid=%u gid=%u mode=%o\n",
                        (unsigned)a.va_uid, (unsigned)a.va_gid, (unsigned)(a.va_mode & 07777));
        return EPERM;
    }
    if (!dir && (!VATTR_IS_SUPPORTED(&a, va_nlink) || a.va_nlink != 1 ||
        !VATTR_IS_SUPPORTED(&a, va_data_size) || a.va_data_size != size)) return EINVAL;
    return 0;
}
enum d6_op { D6_EarlyRead, D6_Read, D6_Create };
static int k70_d6_io(unsigned role, struct k70_d6_record *r, enum d6_op op)
{
    const bool create = op == D6_Create, early = op == D6_EarlyRead;
    if ((early ? !k70_usb_return_armed() : !k70_d6_healthy()) ||
        (role != D6_Check && role != D6_Native)) return EBUSY;
    if (create && !k70_d6_valid(r, role)) return EINVAL;
    const char *path = role == D6_Check ? k70_d6_check_path : k70_d6_native_path;
    vfs_context_t ctx = early ? vfs_context_current() : vfs_context_kernel();
    vnode_t dir = NULLVP, held = NULLVP, vp = NULLVP;
    const int lookup = VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOFOLLOW_ANY;
    int err = vnode_lookup(K70_D6_LOG_DIR, lookup, &dir, ctx);
    if (err) return err == ENOENT ? ENOTDIR : err;
    err = k70_d6_permissions(dir, ctx, true, 0);
    if (!err) {
        const struct vfsstatfs *fs = vfs_statfs(vnode_mount(dir));
        if (!fs || strcmp(fs->f_mntonname, "/private/var") ||
            strcmp(fs->f_fstypename, "apfs")) err = EXDEV;
    }
    if (!err && !create) {
        err = vnode_lookup(path, lookup, &held, ctx);
        if (!err && vnode_mount(held) != vnode_mount(dir)) err = EXDEV;
        if (!err) err = k70_d6_permissions(held, ctx, false, sizeof(*r));
    }
    const int access = create ? FWRITE : FREAD;
    int left = (int)sizeof(*r);
    if (!err) {
        // vnode_open translates VNODE_LOOKUP_NOFOLLOW_ANY to O_NOFOLLOW_ANY.
        // vn_open_auth rejects the redundant O_NOFOLLOW bit with EINVAL.
        err = vnode_open(path, access | O_NONBLOCK |
            (create ? (O_CREAT | O_EXCL) : 0), 0600, lookup, &vp, ctx);
        if (!err) {
            if ((held && held != vp) || vnode_mount(vp) != vnode_mount(dir)) err = EXDEV;
            if (!err) err = k70_d6_permissions(vp, ctx, false, create ? 0 : sizeof(*r));
            if (!err && (early ? !k70_usb_return_armed() : !k70_d6_healthy())) err = EBUSY;
            if (!err) err = vn_rdwr(create ? UIO_WRITE : UIO_READ, vp, (caddr_t)r, left,
                0, UIO_SYSSPACE, create ? (IO_SYNC | IO_UNIT) : 0, vfs_context_ucred(ctx),
                &left, vfs_context_proc(ctx));
            if (!err && left != 0) err = EIO;
            const int closed = vnode_close(vp, access, ctx);
            if (!err) err = closed;
        }
    }
    if (held) vnode_put(held);
    vnode_put(dir);
    if (!err && !k70_d6_valid(r, role)) return EINVAL;
    return err;
}
// Only sampled inside the armed diagnostic worker. No socket creation,
// connection, address reporting, payload access or change of socket options.
#include <sys/proc_internal.h>
#include <sys/file_internal.h>
#include <sys/socket.h>
#include <sys/socketvar.h>
#include <sys/kpi_socket.h>
#include <net/kpi_interface.h>
#include <net/if.h>
#include <netinet/in.h>

#include <sys/proc_private.h>
#include <sys/bsdtask_info.h>
#include <sys/user.h>
#include <kern/task.h>
#include <kern/thread.h>
#include <netinet/in_pcb.h>

extern const char *proc_name_address(void *);
// The factory com.apple.mobile.lockdown service supplies both IPv4 and IPv6
// stream sockets via launchd. Match only the configured local TCP service.
// Do not inspect peers, socket buffers, paths, thread stacks or task memory.
static int k70_d6_process_sockets(proc_t p, void *arg)
{
    const char *name = proc_name_address(p);
    const bool broker = name && proc_pid(p) == 1 && !strcmp(name, "launchd");
    if (!broker && (!name || strcmp(name, "lockdownd"))) return PROC_RETURNED;
    uint32_t *out = arg;
    uint32_t *target = out + (broker ? 4 : 5);
    *target |= 1u;
    if (!broker) {
        out[0] |= 1u;
        task_t task = proc_task(p);
        out[6] = (uint32_t)proc_pid(p);
        if (task) {
            struct proc_taskinfo_internal t = {0};
            fill_taskprocinfo(task, &t);
            out[7] = (uint32_t)t.pti_threadnum;
            out[8] = (uint32_t)t.pti_syscalls_mach;
            out[9] = (uint32_t)t.pti_syscalls_unix;
            out[10] = (uint32_t)t.pti_csw;
            out[11] = (uint32_t)t.pti_messages_sent;
            out[12] = (uint32_t)t.pti_messages_received;
            out[14] = 1u | (get_task_pidsuspended(task) ? 2u : 0u) |
                (get_task_suspended(task) ? 4u : 0u) | (get_task_frozen(task) ? 8u : 0u) |
                (t.pti_numrunning > 0 ? 16u : 0u);
            // Only aggregate scheduler hints and counts, never task data,
            // register state, stack contents, thread names or wait objects.
            struct uthread *ut;
            proc_lock(p);
            TAILQ_FOREACH(ut, &p->p_uthlist, uu_list) {
                if (out[16] >= 64) {out[14] |= 32u; break;}
                thread_t th = get_machthread(ut);
                if (!th) {out[14] |= 64u; continue;}
                const unsigned h = thread_get_block_hint(th);
                out[15] |= 1u << (h < 31 ? h : 31u);
                ++out[16];
            }
            proc_unlock(p);
        }
    }
    proc_fdlock_spin(p);
    int after = p->p_fd.fd_afterlast;
    proc_fdunlock(p);
    const int bound = broker ? 1536 : 96;
    if (after > bound) *target |= 2u;
    for (int fd = 0; fd < after && fd < bound; ++fd) {
        struct fileproc *fp = NULL;
        if (fp_get_ftype(p, fd, DTYPE_SOCKET, ENOTSOCK, &fp)) continue;
        socket_t so = (socket_t)fp_get_data(fp);
        int family = 0, type = 0, protocol = 0;
        if (so && !sock_gettype(so, &family, &type, &protocol)) {
            if (!broker) out[0] |= 2u;
            if (type == SOCK_STREAM && protocol == IPPROTO_TCP && (family == AF_INET || family == AF_INET6)) {
                const int shift = family == AF_INET ? 4 : 12;
                socket_lock(so, 1);
                const bool exact = sotoinpcb(so) && ntohs(sotoinpcb(so)->inp_lport) == 62078;
                const bool listener = (so->so_options & SO_ACCEPTCONN) != 0;
                if (exact && broker && listener) {
                    out[family == AF_INET ? 17 : 18] = so->so_qlen;
                    if (family == AF_INET) out[19] = so->so_qlimit;
                }
                const bool queued = listener && so->so_qlen > 0;
                const bool partial = listener && so->so_incqlen > 0;
                const bool connected = (so->so_state & SS_ISCONNECTED) != 0;
                socket_unlock(so, 1);
                const unsigned flags = 1u | (listener ? 2u : 0u) | (queued ? 4u : 0u) |
                    (partial ? 8u : 0u) | (connected ? 16u : 0u);
                if (!broker) out[0] |= flags << shift;
                if (exact) *target |= flags << shift;
            }
        } else {
            *target |= 4u;
            if (!broker) out[0] |= 4u;
        }
        if (fp_drop(p, fd, fp, 0)) {
            *target |= 8u;
            if (!broker) out[0] |= 8u;
        }
    }
    return PROC_RETURNED;
}

static void k70_d6_network_observe(uint32_t *out)
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    out[13] = (uint32_t)(ns / 1000000u);
    proc_iterate(PROC_ALLPROCLIST, k70_d6_process_sockets, out, NULL, NULL);
    ifnet_t local = NULL;
    if (ifnet_find_by_name("lo0", &local) || !local) return;
    unsigned flags = ifnet_flags(local);
    out[1] = 1u | ((flags & IFF_UP) ? 2u : 0u) | ((flags & IFF_RUNNING) ? 4u : 0u) |
        ((flags & IFF_LOOPBACK) ? 8u : 0u);
    for (unsigned i = 0; i < 2; ++i) {
        ifaddr_t *list = NULL;
        if (!ifnet_get_address_list_family(local, &list, i ? AF_INET6 : AF_INET)) {
            out[1] |= 0x100u << i;
            if (list && list[0]) out[1] |= 0x10u << i;
            if (list) ifnet_free_address_list(list);
        }
    }
    struct ifnet_stats_param stats = {0};
    if (!ifnet_stat(local, &stats)) {
        out[1] |= 0x40u;
        if (stats.errors_in || stats.errors_out || stats.dropped) out[1] |= 0x80u;
        out[2] = (uint32_t)stats.packets_in;
        out[3] = (uint32_t)stats.packets_out;
    }
    ifnet_release(local);
}

static void k70_d6_describe(const struct k70_d6_record *r)
{
    printf("[k70-d6rec] build=" K70_D6_STAMP " role=%u bytes=%u sum=%08x\n",
        r->role, r->bytes, r->checksum);
    for (unsigned i = 0; i < D6_Samples; ++i) {
        const uint32_t *s = r->sample[i];
        // Pace only the late check worker, never the pre-launchd VFS hook.
        // A missing line still invalidates the entire individual record.
        if (r->role == D6_Check) k70_sleep_ms(40);
        printf("[k70-d6rec] r=%u i=%u probe=%u mode=%u x=%x m=%x bytes=%x ram=%u meta=%x sub=%x stage=%d start=%u id=%x\n",
            r->role,i,s[0],s[1],s[2],s[3],s[4],s[5],s[6],s[7],(int)s[8],s[9],s[10]);
        printf("[k70-d6rec] r=%u i=%u irq=%u on=%u off=%u reset=%x cable=%x changes=%x batt=%d temp=%d usb=%d type=%d mv=%d pressure=%u dsp=%u\n",
            r->role,i,s[11],s[12],s[13],s[14],s[15],s[16],(int)s[17],(int)s[18],(int)s[19],(int)s[20],(int)s[21],s[22],s[23]);
        printf("[k70-d6rec] r=%u i=%u vbus=%d services=%x power=%u core=%u ctl=%u sts=%x addr=%u ep=%x pending=%u event=%x\n",
            r->role,i,(int)s[24],s[25],s[26],s[27],s[28],s[29],s[30],s[31],s[32],s[33]);
        printf("[k70-d6rec] r=%u i=%u route=%u before=%x after=%x busy=%u slotbank=%x checks=%x\n",
            r->role,i,s[34],s[35],s[36],s[37],s[38],s[39]);
        printf("[k70-d6rec] r=%u i=%u sockets=%x local=%x rx=%u tx=%u\n",
            r->role,i,s[40],s[41],s[42],s[43]);
        printf("[k70-d6rec] r=%u i=%u broker=%x server=%x worker=%u nth=%u mach=%u bsd=%u csw=%u sent=%u recv=%u mono=%u\n",
            r->role,i,s[44],s[45],s[46],s[47],s[48],s[49],s[50],s[51],s[52],s[53]);
        printf("[k70-d6rec] r=%u i=%u task=%x hints=%x observed=%u depth4=%u depth6=%u limit4=%u\n",
            r->role,i,s[54],s[55],s[56],s[57],s[58],s[59]);
    }
}
static unsigned d6_prior;
static unsigned k70_d6_role(void)
{
    unsigned role = 0, cdc = 2, secs = 0;
    if (!PE_parse_boot_argn("k6usb", &role, sizeof(role)) ||
        !PE_parse_boot_argn("vermeer_usb", &cdc, sizeof(cdc)) ||
        !PE_parse_boot_argn("k70_reset_s", &secs, sizeof(secs)) ||
        (secs != 205 && !(secs == 360 && role == D6_Native && cdc == 0)) || !k70_usb_return_armed() ||
        !((role == D6_Check && cdc == 1) || (role == D6_Native && cdc == 0))) return 0;
    return role;
}
void k70_d6_after_mount(void);
void k70_d6_after_mount(void)
{
    const unsigned role = k70_d6_role();
    if (!role) return;
    struct k70_d6_record r = {0};
    const int ctl = k70_d6_io(D6_Check, &r, D6_EarlyRead);
    if (!ctl && role == D6_Check)
        printf("[k70-d6rec] persisted build=" K70_D6_STAMP " control_sum=%08x\n",r.checksum);
    const int device = k70_d6_io(D6_Native, &r, D6_EarlyRead);
    printf("[k70-d6rec] mounted build=" K70_D6_STAMP " ctl=%d device=%d read_only=1\n",ctl,device);
    if (!device && role == D6_Check) k70_d6_describe(&r);
    const unsigned state = (ctl == 0 ? 1u : 0u) | (device == 0 ? 2u : 0u) |
        ((ctl && ctl != ENOENT) || (device && device != ENOENT) ? 4u : 0u);
    __atomic_store_n(&d6_prior, state, __ATOMIC_RELEASE);
}
static void k70_d6_receipt(void *arg, wait_result_t result __unused)
{
    const unsigned role = (unsigned)(uintptr_t)arg;
    struct k70_d6_record current = { .magic = 0x3644374bu, .version = 5,
        .build = K70_D6_NUMBER, .role = role, .count = D6_Samples, .bytes = sizeof(current) };
    struct k70_d6_record prior = {0};
    const unsigned fields[] = {44,45,21,46,47,48,49,50,0,19,1,11,12,13,14,20,35};
    unsigned seconds = 0;
    if (!PE_parse_boot_argn("k70_reset_s", &seconds, sizeof(seconds))) return;
    const bool extended = role == D6_Native && seconds == 360;
    for (unsigned i = 0; i < D6_Samples; i++) {
        // For the long observation, sample on either side of the host's
        // service connection timeout. Leave 80 s before normal shutdown.
        if (i) k70_sleep_ms(extended ? (i == 1 ? 80000u : 100000u) : 40000u);
        if (!k70_usb_return_armed()) return;
        uint32_t *s = current.sample[i];
        for (unsigned j = 0; j < sizeof(fields)/sizeof(fields[0]); ++j)
            s[j] = __atomic_load_n(&native_usb_stats[fields[j]], __ATOMIC_ACQUIRE);
        s[17] = native_battery_stats[0]; s[18] = native_battery_stats[4];
        s[19] = native_charger_stats[0]; s[20] = native_charger_stats[1]; s[21] = native_charger_stats[6];
        s[22] = sheng_thermal_pressure_level; s[23] = native_qrtr_stats[11];
        k70_usb_sample(s+24, 10);
        k70_d6_network_observe(s+40);
        for (unsigned j = 0; j < 6; ++j)
            s[34+j] = __atomic_load_n(&native_usb_stats[22+j], __ATOMIC_ACQUIRE);
    }
    current.checksum = k70_d6_integrity(&current);
    if (role == D6_Check) k70_d6_describe(&current);
    const unsigned previous = __atomic_load_n(&d6_prior, __ATOMIC_ACQUIRE);
    int ctl = k70_d6_io(D6_Check, &prior, D6_Read);
    int device = k70_d6_io(D6_Native, &prior, D6_Read);
    printf("[k70-d6rec] existing ctl=%d device=%d healthy=%d\n",ctl,device,k70_d6_healthy());
    if (!device && role == D6_Check && !(previous & 2u)) k70_d6_describe(&prior);
    if (device != ENOENT || (previous & 6u)) return;
    if (role == D6_Check) {
        if (ctl != ENOENT) return;
    } else if (ctl != 0 && !(ctl == ENOENT && (previous & 1u))) return;
    const int saved = k70_d6_io(role, &current, D6_Create);
    const int readback = saved ? -1 : k70_d6_io(role, &prior, D6_Read);
    const bool same = !saved && !readback && !memcmp(&prior, &current, sizeof(current));
    printf("[k70-d6rec] role=%u create=%d read=%d verified=%d\n",role,saved,readback,same);
}
static void k70_d6_start_receipt(void)
{
    const unsigned role = k70_d6_role();
    if (!role) return;
    thread_t th = THREAD_NULL;
    if (kernel_thread_start(k70_d6_receipt, (void *)(uintptr_t)role, &th) == KERN_SUCCESS)
        thread_deallocate(th);
    else printf("[k70-d6rec] worker unavailable\n");
}
#endif
