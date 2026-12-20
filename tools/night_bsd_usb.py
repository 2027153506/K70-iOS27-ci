"""Isolated K70 Night Sprint builder: bsd_init + CDC ACM USB Debug + 8-core SMP probes.

Completely isolated in build/vermeer-v57ap/night-sprint/bsd-usb/ and
build/iphone-prelink/night-bsd-usb/. Never modifies any of the 5 sealed manifests
or prior build outputs. Reuses the verified sealed SILICIUM_UEFI.fd (PoC clean +
GetMap + K70Progress + K70OneShot) read-only and keeps internal UFS hard-disabled
(K70ControllerEnabled() == false).
"""
import copy
import difflib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace

import diagnostic_kernel as base
import handoff
from iphone import ARGS, DRIVER, PHONE, POLICY, PROFILE, check_policies, link
from prelink_phone import build as prelink
from ram_trial import CONFIG, MACHO, wrapper
from unixnu.devicetree import generate
from unixnu.payload import check_args, check_native_root, write_volume
from verify_console import check_image
from verify_storage import audit_fileset
from vermeer_map import (FDT, HW, LAB, PORT, REPORT, ROOT, TREE, WINDOW,
                         atomic, digest, load, require, save, sha)
from vermeer_menu import bootimg, verify_image
from vermeer_payload import parse_adt, policies, readback, trust_bundle

NIGHT_SRC = ROOT / 'ports/vermeer-v57ap-night'
AREA = LAB / 'night-sprint/bsd-usb'
DEV = AREA / 'vermeer'
OUT = AREA / 'out/vermeer' / PHONE / 'vermeer'
STAGE = OUT / 'tree'
KERNEL = OUT / 'kernel/kernel.macho'
PACK_OUT = AREA / 'pack'
TAG = 'night-bsd-usb'

# Read-only references to already-verified sealed UEFI FD & panic screen source.
SEALED_EFI_ROOT = LAB / 'xnu-bringup/firmware'
SEALED_FD = SEALED_EFI_ROOT / 'Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd'
SEALED_FD_SHA = '55c0b7d4bd6d2f4859918eda42a632da3c2bc2f679fd555003ec33981904aefe'
SEALED_PANIC_SRC = PORT / 'k70-panic-screen.c'

ARGS_NIGHT = [
    '-D', str(DEV), '--os', PHONE, '--out', str(AREA / 'out'), *ARGS[6:],
    '--local-module', 'driver:ShengUfs=' + str(DEV / 'drivers/ShengUfs'),
]

COMMON_ARGS = (
    '-v', 'serial=3', 'debug=0x14e', 'use_contiguous_hint=0',
    'kt_fixed_zones=120', '-no_slto_panic',
    'sched_preemption_disable_debug_mode=0',
    'interrupt-masked-debug-mode=0',
    'vermeer_usb=1', 'k70_reset_s=50',
)

VARIANTS = {
    'p1-bsd': dict(
        title='K70 Night P1 BSD',
        args=COMMON_ARGS,
        image=PACK_OUT / 'vermeer-night-p1-bsd.img',
        fat=PACK_OUT / 'night-p1-bsd.fat',
        report=REPORT / 'night-p1-bsd-build.json',
        volume_label='K70NP1',
        smp=False,
    ),
    'p2-smp': dict(
        title='K70 Night P2 SMP8',
        args=(*COMMON_ARGS, 'sheng-smp=1', 'armcpu-spi-ipi=1', 'armcpu-self-ipi=1', 'k70_oracle=1'),
        image=PACK_OUT / 'vermeer-night-p2-smp.img',
        fat=PACK_OUT / 'night-p2-smp.fat',
        report=REPORT / 'night-p2-smp-build.json',
        volume_label='K70NP2',
        smp=True,
    ),
}

BAND_PAINT = """
  ldr x1, [{args}, #0x28]
  cbz x1, 2f
  ldr x2, [{args}, #0x38]
  ldr x3, [{args}, #0x48]
  mul x2, x2, x3
  lsr x2, x2, #4
  bic x2, x2, #7
  mov x4, #{band}
  mul x5, x2, x4
  add x1, x1, x5
  movz w6, #{lo}
  movk w6, #{hi}, lsl #16
1:
  stp w6, w6, [x1], #8
  subs x2, x2, #8
  b.hi 1b
  dsb sy
2:
"""


def make_config(title, line):
    return f"""version = 1
[boot]
timeout = 4
default = "xnu"
[kits]
autoload = false
[[entry]]
id = "xnu"
title = "{title}"
type = "xnu"
path = "Payloads/kernel.macho"
args = "{line}"
[[entry]]
id = "reset"
title = "Restart"
type = "action"
action = "reset"
[[entry]]
id = "shutdown"
title = "Power off"
type = "action"
action = "shutdown"
""".encode()


def generate_xnu_patch():
    """Create unified diff adding k70_night_debug + k70_night_usb + hooks."""
    xnu_base = base.STAGE / '.cache/xnu-work'
    parts = []

    # 1. Add the 4 new source/header files under bsd/dev/
    for fname in ('k70_log_ring.h', 'k70_usb_protocol.h', 'k70_night_debug.c', 'k70_night_usb.c'):
        content = (NIGHT_SRC / fname).read_text()
        rel = 'bsd/dev/' + fname
        parts.append(''.join(difflib.unified_diff([], content.splitlines(True), '/dev/null', 'b/' + rel)))

    # 2. bsd/conf/files
    rel = 'bsd/conf/files'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'bsd/dev/memdev.c\t\t\tstandard\n',
        'bsd/dev/k70_night_debug.c\t\tstandard\n'
        'bsd/dev/k70_night_usb.c\t\t\tstandard\n'
        'bsd/dev/memdev.c\t\t\tstandard\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # 3. osfmk/console/serial_console.c (_cnputs mirror before disableConsoleOutput)
    rel = 'osfmk/console/serial_console.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        '_cnputs(char *c, int size, bool poll)\n{\n\tif (disableConsoleOutput) {\n',
        '_cnputs(char *c, int size, bool poll)\n{\n'
        '\textern void k70_debug_append(const char *, int);\n'
        '\tk70_debug_append(c, size);\n'
        '\tif (disableConsoleOutput) {\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # 4. pexpert/arm/pe_kprintf.c (serial_putc_crlf mirror from boot second 0)
    rel = 'pexpert/arm/pe_kprintf.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        'serial_putc_crlf(char c)\n{\n\tif (c == \'\\n\') {\n',
        'serial_putc_crlf(char c)\n{\n'
        '\textern void k70_debug_append(const char *, int);\n'
        '\tk70_debug_append(&c, 1);\n'
        '\tif (c == \'\\n\') {\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # 5. osfmk/kern/startup.c (launch USB debug + hard watchdog right after kPETextScreen, then continue to bsd_init!)
    rel = 'osfmk/kern/startup.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        '\tinitialize_screen(NULL, kPETextScreen);\n',
        '\tinitialize_screen(NULL, kPETextScreen);\n'
        '#if DEVELOPMENT\n'
        '\textern void k70_night_boot_hook(void);\n'
        '\tk70_night_boot_hook();\n'
        '#endif\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    # 6. bsd/kern/bsd_init.c (log bsd_init completion + bounded 1st-failure mountroot drain & PSCI reset)
    rel = 'bsd/kern/bsd_init.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        '\tbsd_init_kprintf("calling inittodr\\n");\n\tinittodr(0);\n',
        '\tbsd_init_kprintf("calling inittodr\\n");\n\tinittodr(0);\n'
        '#if DEVELOPMENT\n'
        '\tprintf("K70 NIGHT: bsd_init subsystems complete -> entering setconf/vfs_mountroot\\n");\n'
        '#endif\n',
    )
    mod = base.replace_once(
        mod,
        '\t\t\tif (++vermeer_mountroot_failures >= 8) {\n'
        '\t\t\t\tpanic("vermeer: vfs_mountroot failed %d times, errno %d",\n'
        '\t\t\t\t    vermeer_mountroot_failures, err);\n'
        '\t\t\t}\n',
        '\t\t\tif (++vermeer_mountroot_failures >= 1) {\n'
        '#if DEVELOPMENT\n'
        '\t\t\t\textern void k70_night_mountroot_reached(int);\n'
        '\t\t\t\tk70_night_mountroot_reached(err);\n'
        '#endif\n'
        '\t\t\t\tpanic("vermeer: vfs_mountroot failed %d times, errno %d",\n'
        '\t\t\t\t    vermeer_mountroot_failures, err);\n'
        '\t\t\t}\n',
    )
    parts.append(''.join(difflib.unified_diff(orig.splitlines(True), mod.splitlines(True), 'a/' + rel, 'b/' + rel)))

    return ''.join(parts)


def prepare():
    check_policies()
    require(not AREA.is_symlink() and not DEV.is_symlink(), 'unsafe build path')
    DEV.mkdir(parents=True, exist_ok=True)
    link(AREA / 'driver', DRIVER)
    link(AREA / 'out/feeds', DRIVER.parent / 'out/feeds')
    link(STAGE / 'build/verified-root-24A446', POLICY)
    for path in ('configs', 'package', 'dts', 'feeds.toml', 'scripts/package.sh', 'scripts/policies'):
        link(DEV / path, base.DEV / path)

    # Copy board.toml without redundant build-fileset-release-reference.py (we reuse sealed CLT_REF!).
    bt = (base.DEV / 'board.toml').read_text()
    bt = base.replace_once(bt, ', "build-fileset-release-reference.py --tree . --lto"', '')
    atomic(DEV / 'board.toml', bt.encode())
    atomic(DEV / 'scripts/prepare-xnu-source.py', (base.DEV / 'scripts/prepare-xnu-source.py').read_bytes())
    atomic(DEV / 'scripts/build-sheng-source-storage.py', (base.DEV / 'scripts/build-sheng-source-storage.py').read_bytes())

    for path in ('drivers', 'patches'):
        dest = DEV / path
        require(not dest.is_symlink() and dest.resolve().is_relative_to(AREA.resolve()), 'unsafe copy dir')
        shutil.copytree(base.DEV / path, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))

    # Verify diagnostic storage closure (K70ControllerEnabled() == false) is intact!
    for rel in base.PINS:
        if rel.endswith('.cpp') or rel.endswith('.h'):
            pinned = (base.BOARD / rel).read_text()
            require((DEV / rel).read_text() == base.transform(rel, pinned), 'diagnostic storage gate drifted: ' + rel)

    shutil.copytree(base.STAGE / '.cache/sources', STAGE / '.cache/sources', dirs_exist_ok=True)

    diff = generate_xnu_patch()
    patches = DEV / 'patches/xnu'
    atomic(patches / 'k70-night-usb-debug.patch', diff.encode())
    series = (patches / 'series').read_text().splitlines()
    if 'k70-night-usb-debug.patch' not in series:
        series.append('k70-night-usb-debug.patch')
    atomic(patches / 'series', ('\n'.join(series) + '\n').encode())

    subprocess.run([sys.executable, DRIVER / 'unixnu', 'defconfig', 'vermeer_defconfig', *ARGS_NIGHT], check=True)
    require((OUT / '.config').read_bytes() == (base.OUT / '.config').read_bytes(), 'kernel .config drifted')
    print('PASS staged isolated night-bsd-usb XNU tree (UFS closed, USB debug + watchdog + bsd_init)', flush=True)


def compile_and_prelink(tag=TAG):
    prepare()
    subprocess.run([sys.executable, DRIVER / 'unixnu', 'build', 'kernel', '--skip-prelink', *ARGS_NIGHT, '-j', '6'], check=True)
    require(KERNEL.is_file(), 'missing compiled native kernel')

    # Verify symbols in native kernel before prelink
    syms = subprocess.check_output(['nm', '-n', str(KERNEL)], text=True)
    for sym in ('_k70_night_boot_hook', '_k70_night_usb_start', '_k70_night_mountroot_reached', '_k70_debug_append'):
        require(f' {sym}\n' in syms, f'missing expected symbol {sym} in native kernel')
    print('PASS compiled native night-bsd-usb kernel with USB debug + watchdog + mountroot symbols', flush=True)

    native = load(REPORT / 'vermeer-native.json')
    proof = check_image(KERNEL, False)
    pre = prelink(native=KERNEL, reference=base.CLT_REF, tag=tag, board_symbols=True)
    require(pre['policy_pass'] and (pre['missing'], pre['stubbed']) == (1, 6), 'prelink regression: ' + str(pre))
    final = ROOT / pre['candidate']
    require(audit_fileset(final.read_bytes(), native)['returns_false_before_io'], 'UFS gate open in prelinked fileset!')
    after = check_image(final, True)
    require(proof['bootstrap_switch_offset'] == after['bootstrap_switch_offset'], 'lost console switch')
    save(REPORT / f'{tag}-kernel.json', dict(
        native=proof,
        fileset=after,
        candidate=pre['candidate'],
        prelink_report=f'reports/iphone-prelink-{tag}.json',
        patch_sha256=sha(DEV / 'patches/xnu/k70-night-usb-debug.patch'),
        native_storage_closed=True,
        allow_flash=False,
    ))
    print(f'PASS prelinked {tag} fileset verified (policy_pass=True, UFS closed):', final, flush=True)
    return final


def patch_probes(src_kernel, dst_kernel):
    """Inject Stage-1 BLUE, Stage-2 MAGENTA, and 25s auto-reset panic screen into kernel copy."""
    raw = bytearray(src_kernel.read_bytes())
    native = load(REPORT / 'vermeer-native.json')
    require(audit_fileset(bytes(raw), native)['returns_false_before_io'], 'source UFS gate open')

    sys.path.insert(0, str(ROOT / 'src/UniXNU-ios/scripts'))
    spec = importlib.util.spec_from_file_location('xnu_probe_night', ROOT / 'src/UniXNU-ios/scripts/patch-xnu-entry-probe.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    probe.load_segments(raw)
    names = probe.rebase(src_kernel, raw)

    entry_va = probe.ENTRY_VA
    start_first_cpu = probe.START_FIRST_CPU
    mmu_va = probe.MMU_ENABLE_VA
    panic_va = probe.PANIC_VA
    common_va = names.get('_panic_trap_to_debugger')
    require(common_va is not None, 'missing _panic_trap_to_debugger')

    def word(va):
        return struct.unpack_from('<I', raw, probe.file_offset(va))[0]

    require(word(entry_va) == probe.branch(entry_va, start_first_cpu), 'unexpected entry branch')
    require(word(mmu_va) == 0xD5181000, 'unexpected SCTLR_EL1 enable insn')

    cave1 = entry_va + 8
    cave2 = cave1 + 0x50
    panic_cave = cave2 + 0x50
    cave_end = probe.PANIC_CAVE_END
    pad_slice = raw[probe.file_offset(cave1):probe.file_offset(cave_end)]
    require(len(pad_slice) % 4 == 0 and all(w == 0xD503201F for (w,) in struct.iter_unpack('<I', pad_slice)),
            'expected pure NOP padding in entry cave')

    src1 = '.text\n.global _start\n_start:\n' + BAND_PAINT.format(args='x0', band=1, lo='0x00FF', hi='0xFF00') + '  b target\n'
    src2 = '.text\n.global _start\n_start:\n' + BAND_PAINT.format(args='x20', band=2, lo='0x00FF', hi='0xFFFF') + '  msr SCTLR_EL1, x0\n  b target\n'

    with tempfile.TemporaryDirectory(dir=PACK_OUT) as tmpdir:
        tmp = Path(tmpdir)
        old_uefi = os.environ.get('UNIXNU_UEFI')
        os.environ['UNIXNU_UEFI'] = str(LAB / 'firmware')
        try:
            code1 = probe.assemble(src1, cave1, {'target': start_first_cpu}, tmp)
            code2 = probe.assemble(src2, cave2, {'target': mmu_va + 4}, tmp)
            require(len(code1) <= 0x50 and len(code2) <= 0x50, 'band probe too large')
            pcode, pload, pentry = probe.assemble_c(SEALED_PANIC_SRC, panic_cave, tmp, names)
            pcommon = probe.panic_common_entry(tmp, pcode, pload)
        finally:
            if old_uefi is None:
                os.environ.pop('UNIXNU_UEFI', None)
            else:
                os.environ['UNIXNU_UEFI'] = old_uefi

    require(pload >= panic_cave and pload + len(pcode) <= cave_end, 'panic screen overflows cave')
    raw[probe.file_offset(cave1):probe.file_offset(cave1) + len(code1)] = code1
    raw[probe.file_offset(cave2):probe.file_offset(cave2) + len(code2)] = code2
    raw[probe.file_offset(pload):probe.file_offset(pload) + len(pcode)] = pcode
    struct.pack_into('<I', raw, probe.file_offset(entry_va), probe.branch(entry_va, cave1))
    struct.pack_into('<I', raw, probe.file_offset(mmu_va), probe.branch(mmu_va, cave2))
    struct.pack_into('<I', raw, probe.file_offset(panic_va), probe.branch(panic_va, pentry))
    struct.pack_into('<I', raw, probe.file_offset(common_va), probe.branch(common_va, pcommon))

    patched = bytes(raw)
    atomic(dst_kernel, patched)
    require(audit_fileset(patched, native)['returns_false_before_io'], 'patched kernel broke UFS gate')
    subprocess.run([sys.executable, ROOT / 'src/UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py', dst_kernel], check=True)
    return dict(
        source_sha256=sha(src_kernel),
        patched_sha256=sha(dst_kernel),
        stage1_blue_va=hex(cave1),
        stage2_magenta_va=hex(cave2),
        panic_screen_va=hex(pentry),
        panic_common_va=hex(pcommon),
        panic_screen_bytes=len(pcode),
        native_storage_closed=True,
    )


def assemble_night_adt():
    """SM8550/K70 ADT with vmm-present, sleep-disabled, CTRR=0, maxvnodes=66560, boot-manifest-hash."""
    cfg = copy.deepcopy(PROFILE)
    cfg['payload']['adt']['owned_memory_size'] = hex(handoff.WINDOW_SIZE)
    cfg.setdefault('adt', {}).setdefault('defaults', {}).setdefault('u32', {})
    cfg['adt']['defaults']['u32']['vmm-present'] = 1
    cfg['adt']['defaults']['u32']['sleep-disabled'] = 1
    cfg['adt']['defaults']['u32']['kern.maxvnodes'] = 66560
    cfg['adt'].setdefault('chosen', {}).setdefault('u32', {})
    cfg['adt']['chosen']['u32']['kernel-ctrr-to-be-enabled'] = 0
    import hashlib
    cfg['adt'].setdefault('chosen', {}).setdefault('bytes', {})
    cfg['adt']['chosen']['bytes']['boot-manifest-hash'] = hashlib.sha384(b'VermeerBringup.BootSet.v1\0').hexdigest()
    require(sha(HW) == load(REPORT / 'vermeer-board.json')['xnu_dtb_sha256'], 'hardware DTB changed')
    data = generate(HW, cfg, trust=True, root_policies=True, data=False)
    d = parse_adt(data)
    read = lambda p, k: int.from_bytes(d[p][k], 'little')
    require(read('/defaults', 'vmm-present') == 1 and read('/defaults', 'sleep-disabled') == 1
            and read('/defaults', 'kern.maxvnodes') == 66560
            and read('/chosen', 'kernel-ctrr-to-be-enabled') == 0
            and len(d['/chosen']['boot-manifest-hash']) == 48
            and (read('/chosen', 'dram-base'), read('/chosen', 'dram-size')) == WINDOW, 'ADT check failed')
    return data, dict(
        adt_nodes=len(d),
        vmm_present=1,
        sleep_disabled=1,
        kern_maxvnodes=66560,
        kernel_ctrr_to_be_enabled=0,
        boot_manifest_hash_bytes=48,
        dram_base=hex(WINDOW[0]),
        dram_size=hex(WINDOW[1]),
        owned_memory_size=hex(handoff.WINDOW_SIZE),
    )


def pack_variants(only=None, tag=TAG):
    require(sha(SEALED_FD) == SEALED_FD_SHA, 'sealed bring-up FD changed!')
    PACK_OUT.mkdir(parents=True, exist_ok=True)
    src_kernel = ROOT / 'build/iphone-prelink' / tag / 'kernel.experimental.macho'
    require(src_kernel.is_file(), f'missing prelinked {tag} kernel')
    probed = PACK_OUT / (f'kernel-probed-{tag}.macho' if tag != TAG else 'kernel-probed.macho')
    kproof = patch_probes(src_kernel, probed)
    probed_bytes = probed.read_bytes()

    results = {}
    for vname, spec in VARIANTS.items():
        if only is not None and vname not in only:
            continue
        line = check_args(spec['args'])
        check_native_root(probed, spec['args'])
        cfg_data = make_config(spec['title'], line)
        for bad in (b'ufs', b'partition', b'root=', b'initrd', b'install', b'data-reset'):
            require(bad not in cfg_data, 'forbidden config keyword: ' + bad.decode())
        with tempfile.TemporaryDirectory(dir=PACK_OUT) as scratch:
            tmp = Path(scratch)
            trust, trust_entries = trust_bundle(tmp)
            vroot = policies()
            adt, adt_info = assemble_night_adt()
            intended = {
                CONFIG: cfg_data,
                MACHO: probed_bytes,
                MACHO + '.adt': adt,
                MACHO + '.vroot': vroot,
                MACHO + '.trustcache': trust,
            }
            stage = tmp / 'in'
            for name, blob in intended.items():
                atomic(stage / name, blob)
            for item in [stage, *stage.rglob('*')]:
                os.utime(item, (1704067200, 1704067200))
            volume = tmp / 'night.fat'
            write_volume(stage, volume, spec['volume_label'], 96)
            data = readback(volume)
            require(data == intended, 'FAT readback differs')
            mem_proof = handoff.verify(data[MACHO], data[MACHO + '.adt'], data[MACHO + '.trustcache'], data[MACHO + '.vroot'])
            require(mem_proof['segments'] == 10 and mem_proof['window_bytes'] == 1 << 30 and mem_proof['low_only_rejected'],
                    'memory model')

            ctx = SimpleNamespace(board={'firmware': {'config': 'vermeer'}}, tree=TREE, work=tmp)
            menu_img = tmp / 'menu/menu.img'
            bootimg.build(ctx, SEALED_EFI_ROOT, SEALED_FD, FDT, output=menu_img)
            verify_image(menu_img.read_bytes(), SEALED_FD.read_bytes(), FDT.read_bytes())

            first = tmp / 'first/boot.img'
            second = tmp / 'second/boot.img'
            for target_img in (first, second):
                bootimg.build(ctx, SEALED_EFI_ROOT, SEALED_FD, FDT, ramdisk=volume, output=target_img)
            require(sha(first) == sha(second), 'non-reproducible boot image')
            wrapper(first.read_bytes(), volume.read_bytes(), menu_img.read_bytes())
            require(first.stat().st_size <= 805306368, 'exceeds K70 fastboot limit')

            first.chmod(0o400)
            volume.chmod(0o400)
            first.replace(spec['image'])
            volume.replace(spec['fat'])

            rep = dict(
                variant=vname,
                file=str(spec['image'].relative_to(ROOT)),
                bytes=spec['image'].stat().st_size,
                sha256=sha(spec['image']),
                fat_file=str(spec['fat'].relative_to(ROOT)),
                fat_sha256=sha(spec['fat']),
                fd_sha256=SEALED_FD_SHA,
                dtb_sha256=sha(FDT),
                menu_title=spec['title'],
                kernel_args=line,
                smp_enabled=spec['smp'],
                usb_debug_enabled=True,
                watchdog_reset_seconds=50,
                panic_screen_seconds=25,
                trust_entries=trust_entries,
                members={k: digest(v) for k, v in sorted(data.items())},
                adt=adt_info,
                handoff=mem_proof,
                kernel=kproof,
                double_pack_identical=True,
                allow_flash=False,
                internal_storage_enabled=False,
                userspace_supported=False,
                host_verified=True,
            )
            save(spec['report'], rep)
            results[vname] = rep
            print(f"PASS packed & double-verified {vname}: {rep['bytes']} bytes, {rep['sha256']}", flush=True)
    return results


if __name__ == '__main__':
    os.umask(0o077)
    cmd = sys.argv[1:]
    if cmd == ['build']:
        compile_and_prelink()
        pack_variants()
    elif cmd == ['build-p2']:
        compile_and_prelink(tag='night-bsd-usb-p2')
        pack_variants(only=['p2-smp'], tag='night-bsd-usb-p2')
    elif cmd == ['pack']:
        pack_variants()
    else:
        raise SystemExit('usage: night_bsd_usb.py build|build-p2|pack')
