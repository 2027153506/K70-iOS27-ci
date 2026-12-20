"""Daytime K70 Bring-Up Step 1 & Step 2 isolated builder (never touches sealed night-sprint files).

Supports:
  - build-p3: Live CDC ACM USB Debug (with SM8550 SMMU SID 0x40 Stage-1 identity) + 8-core SMP diag
              (internal UFS STILL hard-disabled).
  - pack-p3-gic: Repacks same p3 kernel with `sheng-smp-gic=1` if secondary cores need boot-side GIC wake.
  - build-p4-ro-ufs: Live CDC ACM USB Debug + 100% READ-ONLY ShengUfs probe (shengufs-readonly-probe.patch).
"""
import copy
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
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

DAY_SRC = ROOT / 'ports/vermeer-v57ap-day'
RO_UFS_PATCH = ROOT / 'ports/vermeer-v57ap-night/shengufs-readonly-probe.patch'
AREA = LAB / 'day-bringup'
DEV = AREA / 'vermeer'
OUT = AREA / 'out/vermeer' / PHONE / 'vermeer'
STAGE = OUT / 'tree'
KERNEL = OUT / 'kernel/kernel.macho'
PACK_OUT = AREA / 'pack'

SEALED_EFI_ROOT = LAB / 'xnu-bringup/firmware'
SEALED_FD = SEALED_EFI_ROOT / 'Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd'
SEALED_FD_SHA = '55c0b7d4bd6d2f4859918eda42a632da3c2bc2f679fd555003ec33981904aefe'
DAY_PANIC_SRC = DAY_SRC / 'k70-day-panic-screen.c'

ARGS_DAY = [
    '-D', str(DEV), '--os', PHONE, '--out', str(AREA / 'out'), *ARGS[6:],
    '--local-module', 'driver:ShengUfs=' + str(DEV / 'drivers/ShengUfs'),
]

BASE_ARGS = (
    '-v', 'serial=3', 'debug=0x14e', 'use_contiguous_hint=0',
    'kt_fixed_zones=120', '-no_slto_panic',
    'sched_preemption_disable_debug_mode=0',
    'interrupt-masked-debug-mode=0',
    'vermeer_usb=1', 'k70_reset_s=45', 'k70_oracle=1',
    'sheng-smp=1', 'armcpu-spi-ipi=1', 'armcpu-self-ipi=1',
)

VARIANTS = {
    'p3-usb-smp': dict(
        title='K70 Day P3 USB+SMP',
        args=BASE_ARGS,
        image=PACK_OUT / 'vermeer-day-p3-usb-smp.img',
        fat=PACK_OUT / 'day-p3-usb-smp.fat',
        report=REPORT / 'day-p3-usb-smp-build.json',
        volume_label='K70DP3',
        tag='day-usb-smp',
        ro_ufs=False,
        smp=True,
    ),
    'p3b-smp-gic': dict(
        title='K70 Day P3B SMP+GIC',
        args=(*BASE_ARGS, 'sheng-smp-gic=1'),
        image=PACK_OUT / 'vermeer-day-p3b-smp-gic.img',
        fat=PACK_OUT / 'day-p3b-smp-gic.fat',
        report=REPORT / 'day-p3b-smp-gic-build.json',
        volume_label='K70D3B',
        tag='day-usb-smp',
        ro_ufs=False,
        smp=True,
    ),
    'p4-ro-ufs': dict(
        title='K70 Day P4 RO-UFS',
        args=(*BASE_ARGS, 'native-source-storage=1', 'native-ufs-root=1'),
        image=PACK_OUT / 'vermeer-day-p4-ro-ufs.img',
        fat=PACK_OUT / 'day-p4-ro-ufs.fat',
        report=REPORT / 'day-p4-ro-ufs-build.json',
        volume_label='K70DP4',
        tag='day-ro-ufs',
        ro_ufs=True,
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
    xnu_base = base.STAGE / '.cache/xnu-work'
    parts = []
    for fname, dest_name in (
        ('k70_log_ring.h', 'k70_log_ring.h'),
        ('k70_usb_protocol.h', 'k70_usb_protocol.h'),
        ('k70_day_debug.c', 'k70_night_debug.c'),
        ('k70_day_usb.c', 'k70_night_usb.c'),
    ):
        content = (DAY_SRC / fname).read_text()
        rel = 'bsd/dev/' + dest_name
        parts.append(''.join(difflib.unified_diff([], content.splitlines(True), '/dev/null', 'b/' + rel)))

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

    rel = 'bsd/kern/bsd_init.c'
    orig = (xnu_base / rel).read_text()
    mod = base.replace_once(
        orig,
        '\tbsd_init_kprintf("calling inittodr\\n");\n\tinittodr(0);\n',
        '\tbsd_init_kprintf("calling inittodr\\n");\n\tinittodr(0);\n'
        '#if DEVELOPMENT\n'
        '\tprintf("K70 DAY: bsd_init subsystems complete -> entering setconf/vfs_mountroot\\n");\n'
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


def prepare(ro_ufs=False):
    check_policies()
    require(not AREA.is_symlink() and not DEV.is_symlink(), 'unsafe build path')
    DEV.mkdir(parents=True, exist_ok=True)
    link(AREA / 'driver', DRIVER)
    link(AREA / 'out/feeds', DRIVER.parent / 'out/feeds')
    link(STAGE / 'build/verified-root-24A446', POLICY)
    for path in ('configs', 'dts', 'feeds.toml', 'scripts/package.sh', 'scripts/policies'):
        link(DEV / path, base.DEV / path)

    pkg_dest = DEV / 'package'
    if pkg_dest.is_symlink():
        pkg_dest.unlink()
    elif pkg_dest.exists():
        shutil.rmtree(pkg_dest)
    if ro_ufs:
        shutil.copytree(base.BOARD / 'package', pkg_dest, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        ss_path = pkg_dest / 'SourceStorage.cpp'
        ss_txt = ss_path.read_text()
        ss_txt = base.replace_once(
            ss_txt,
            '\t\tpanic("SourceStorage: UFS %s failed (root step %u)\\n%s", step, native_ufs_root_step, detail);\n',
            '\t\tprintf("K70 RO-UFS RESULT: UFS %s returned false (root step %u)\\n%s\\n", step, native_ufs_root_step, detail);\n'
            '\t\tprintf("K70 RO-UFS RESULT: non-fatal probe mode -> draining USB log cleanly\\n");\n'
            '\t\treturn;\n',
        )
        ss_path.write_text(ss_txt)
    else:
        link(pkg_dest, base.DEV / 'package')

    bt = (base.DEV / 'board.toml').read_text()
    bt = base.replace_once(bt, ', "build-fileset-release-reference.py --tree . --lto"', '')
    atomic(DEV / 'board.toml', bt.encode())
    atomic(DEV / 'scripts/prepare-xnu-source.py', (base.DEV / 'scripts/prepare-xnu-source.py').read_bytes())
    atomic(DEV / 'scripts/build-sheng-source-storage.py', (base.DEV / 'scripts/build-sheng-source-storage.py').read_bytes())

    for path in ('drivers', 'patches'):
        dest = DEV / path
        require(not dest.is_symlink() and dest.resolve().is_relative_to(AREA.resolve()), 'unsafe copy dir')
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(base.DEV / path, dest, ignore=shutil.ignore_patterns('.git', '__pycache__'))

    if ro_ufs:
        # Apply the ASan/UBSan-verified 100% read-only ShengUfs probe patch cleanly onto fresh upstream ShengUfs
        ufs_dest = DEV / 'drivers/ShengUfs'
        shutil.rmtree(ufs_dest)
        shutil.copytree(base.BOARD / 'drivers/ShengUfs', ufs_dest, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        subprocess.run(['patch', '-p1', '-d', str(ufs_dest), '-i', str(RO_UFS_PATCH)], check=True)
        rc_txt = (ufs_dest / 'RootCommands.h').read_text()
        require('k70RoCommandAllowed' in rc_txt, 'RO UFS patch missing choke-point in RootCommands.h!')
        # Add concise read-only LUN0 GPT inspection log right after hostBringUp succeeds.
        nu_path = ufs_dest / 'NativeUfs.cpp'
        nu_txt = nu_path.read_text()
        target_hook = '  native_ufs_root_step = 2;\n'
        ro_log = (
            '  native_ufs_root_step = 2;\n'
            '  {\n'
            '    uint8_t *hdr = static_cast<uint8_t *>(IOMalloc(4096));\n'
            '    uint8_t *ent = static_cast<uint8_t *>(IOMalloc(4096));\n'
            '    if (hdr && ent && hostRead4k(0, 1, 1, hdr) == kIOReturnSuccess) {\n'
            '      uint64_t f_lba = le64(hdr + 40), l_lba = le64(hdr + 48), e_lba = le64(hdr + 72);\n'
            '      uint32_t n_ent = le32(hdr + 80), h_crc = le32(hdr + 16);\n'
            '      printf("K70 RO-UFS: hostBringUp OK! GPT sig=%.8s usable=%llu..%llu entries=%u@lba%llu crc=0x%08x\\n",\n'
            '            reinterpret_cast<const char *>(hdr), (unsigned long long)f_lba,\n'
            '            (unsigned long long)l_lba, n_ent, (unsigned long long)e_lba, h_crc);\n'
            '      if (hostRead4k(0, e_lba, 1, ent) == kIOReturnSuccess) {\n'
            '        for (unsigned k = 0; k < 32 && k < n_ent; ++k) {\n'
            '          const uint8_t *p = ent + k * 128;\n'
            '          uint64_t a = le64(p + 32), b = le64(p + 40);\n'
            '          if (!a && !b) continue;\n'
            '          char nm[37]; unsigned j = 0;\n'
            '          for (; j < 36; ++j) { uint16_t ch = p[56 + j * 2] | (p[57 + j * 2] << 8); if (!ch) break; nm[j] = (ch < 127) ? (char)ch : \'?\'; }\n'
            '          nm[j] = 0;\n'
            '          if (k >= 27 || !strcmp(nm, "userdata") || !strcmp(nm, "unixnu")) {\n'
            '            printf("K70 RO-UFS: GPT[%u] %s lba=%llu..%llu (%llu blocks)\\n", k + 1, nm, (unsigned long long)a, (unsigned long long)b, (unsigned long long)(b - a + 1));\n'
            '          }\n'
            '        }\n'
            '      }\n'
            '    }\n'
            '    if (ent) IOFree(ent, 4096);\n'
            '    if (hdr) IOFree(hdr, 4096);\n'
            '  }\n'
        )
        nu_txt = base.replace_once(nu_txt, target_hook, ro_log)
        nu_path.write_text(nu_txt)
        print('PASS applied 100% read-only ShengUfs probe patch + GPT inspection log', flush=True)
    else:
        for rel in base.PINS:
            if rel.endswith('.cpp') or rel.endswith('.h'):
                pinned = (base.BOARD / rel).read_text()
                require((DEV / rel).read_text() == base.transform(rel, pinned), 'UFS closure drifted: ' + rel)

    shutil.copytree(base.STAGE / '.cache/sources', STAGE / '.cache/sources', dirs_exist_ok=True)

    diff = generate_xnu_patch()
    patches = DEV / 'patches/xnu'
    atomic(patches / 'k70-day-usb-debug.patch', diff.encode())
    series = (patches / 'series').read_text().splitlines()
    if 'k70-day-usb-debug.patch' not in series:
        series.append('k70-day-usb-debug.patch')
    atomic(patches / 'series', ('\n'.join(series) + '\n').encode())

    subprocess.run([sys.executable, DRIVER / 'unixnu', 'defconfig', 'vermeer_defconfig', *ARGS_DAY], check=True)
    require((OUT / '.config').read_bytes() == (base.OUT / '.config').read_bytes(), 'kernel .config drifted')
    print(f'PASS staged isolated day-bringup XNU tree (ro_ufs={ro_ufs})', flush=True)


def compile_and_prelink(tag, ro_ufs=False):
    prepare(ro_ufs=ro_ufs)
    subprocess.run([sys.executable, DRIVER / 'unixnu', 'build', 'kernel', '--skip-prelink', *ARGS_DAY, '-j', '6'], check=True)
    require(KERNEL.is_file(), 'missing compiled native kernel')

    syms = subprocess.check_output(['nm', '-n', str(KERNEL)], text=True)
    for sym in ('_k70_night_boot_hook', '_k70_night_usb_start', '_k70_night_mountroot_reached', '_k70_debug_append'):
        require(f' {sym}\n' in syms, f'missing expected symbol {sym}')
    native = load(REPORT / 'vermeer-native.json')
    proof = check_image(KERNEL, False)
    pre = prelink(native=KERNEL, reference=base.CLT_REF, tag=tag, board_symbols=True)
    require(pre['policy_pass'] and (pre['missing'], pre['stubbed']) == (1, 6), 'prelink regression: ' + str(pre))
    final = ROOT / pre['candidate']
    if not ro_ufs:
        require(audit_fileset(final.read_bytes(), native)['returns_false_before_io'], 'UFS gate open in non-UFS fileset!')
    after = check_image(final, True)
    require(proof['bootstrap_switch_offset'] == after['bootstrap_switch_offset'], 'lost console switch')
    save(REPORT / f'{tag}-kernel.json', dict(
        native=proof,
        fileset=after,
        candidate=pre['candidate'],
        prelink_report=f'reports/iphone-prelink-{tag}.json',
        patch_sha256=sha(DEV / 'patches/xnu/k70-day-usb-debug.patch'),
        ro_ufs_probe=ro_ufs,
        native_storage_closed=(not ro_ufs),
        allow_flash=False,
    ))
    print(f'PASS prelinked {tag} fileset verified (policy_pass=True, ro_ufs={ro_ufs}):', final, flush=True)
    return final


def patch_probes(src_kernel, dst_kernel, ro_ufs=False):
    raw = bytearray(src_kernel.read_bytes())
    native = load(REPORT / 'vermeer-native.json')
    if not ro_ufs:
        require(audit_fileset(bytes(raw), native)['returns_false_before_io'], 'source UFS gate open')

    sys.path.insert(0, str(ROOT / 'src/UniXNU-ios/scripts'))
    spec = importlib.util.spec_from_file_location('xnu_probe_day', ROOT / 'src/UniXNU-ios/scripts/patch-xnu-entry-probe.py')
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
            sub_addr = names.get('_k70_usb_substep')
            panic_src = tmp / 'k70-day-panic-screen.c'
            prefix = f'#define K70_SUBSTEP_ADDR {sub_addr:#x}UL\n' if sub_addr else ''
            panic_src.write_text(prefix + DAY_PANIC_SRC.read_text())
            pcode, pload, pentry = probe.assemble_c(panic_src, panic_cave, tmp, names)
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
    if not ro_ufs:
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
        ro_ufs_probe=ro_ufs,
        native_storage_closed=(not ro_ufs),
    )


def assemble_day_adt():
    cfg = copy.deepcopy(PROFILE)
    cfg['payload']['adt']['owned_memory_size'] = hex(handoff.WINDOW_SIZE)
    cfg.setdefault('adt', {}).setdefault('defaults', {}).setdefault('u32', {})
    cfg['adt']['defaults']['u32']['vmm-present'] = 1
    cfg['adt']['defaults']['u32']['sleep-disabled'] = 1
    cfg['adt']['defaults']['u32']['kern.maxvnodes'] = 66560
    cfg['adt'].setdefault('chosen', {}).setdefault('u32', {})
    cfg['adt']['chosen']['u32']['kernel-ctrr-to-be-enabled'] = 0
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


def pack_variant(vname):
    require(sha(SEALED_FD) == SEALED_FD_SHA, 'sealed bring-up FD changed!')
    PACK_OUT.mkdir(parents=True, exist_ok=True)
    spec = VARIANTS[vname]
    tag = spec['tag']
    ro_ufs = spec['ro_ufs']
    src_kernel = ROOT / 'build/iphone-prelink' / tag / 'kernel.experimental.macho'
    require(src_kernel.is_file(), f'missing prelinked {tag} kernel')
    probed = PACK_OUT / f'kernel-probed-{tag}.macho'
    kproof = patch_probes(src_kernel, probed, ro_ufs=ro_ufs)
    probed_bytes = probed.read_bytes()

    line = check_args(spec['args'])
    check_native_root(probed, spec['args'], vmm_present=True)
    cfg_data = make_config(spec['title'], line)
    bad_words = (b'partition', b'initrd', b'install', b'data-reset') if ro_ufs else (b'partition', b'root=', b'initrd', b'install', b'data-reset')
    for bad in bad_words:
        require(bad not in cfg_data, 'forbidden config keyword: ' + bad.decode())
    with tempfile.TemporaryDirectory(dir=PACK_OUT) as scratch:
        tmp = Path(scratch)
        trust, trust_entries = trust_bundle(tmp)
        vroot = policies()
        adt, adt_info = assemble_day_adt()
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
        volume = tmp / 'day.fat'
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
            ro_ufs_probe=ro_ufs,
            watchdog_reset_seconds=45,
            panic_screen_seconds=25,
            trust_entries=trust_entries,
            members={k: digest(v) for k, v in sorted(data.items())},
            adt=adt_info,
            handoff=mem_proof,
            kernel=kproof,
            double_pack_identical=True,
            allow_flash=False,
            internal_storage_enabled=ro_ufs,
            userspace_supported=False,
            host_verified=True,
        )
        save(spec['report'], rep)
        print(f"PASS packed & double-verified {vname}: {rep['bytes']} bytes, {rep['sha256']}", flush=True)
        return rep


if __name__ == '__main__':
    os.umask(0o077)
    cmd = sys.argv[1:]
    if cmd == ['build-p3']:
        compile_and_prelink(tag='day-usb-smp', ro_ufs=False)
        pack_variant('p3-usb-smp')
        pack_variant('p3b-smp-gic')
    elif cmd == ['build-p4-ro-ufs']:
        compile_and_prelink(tag='day-ro-ufs', ro_ufs=True)
        pack_variant('p4-ro-ufs')
    elif len(cmd) == 2 and cmd[0] == 'pack' and cmd[1] in VARIANTS:
        pack_variant(cmd[1])
    else:
        raise SystemExit('usage: day_usb_smp.py build-p3 | build-p4-ro-ufs | pack <variant>')
