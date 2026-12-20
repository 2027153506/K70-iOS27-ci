"""Isolated K70 XNU bring-up diagnostic builder & verifier.

Combines five targeted fixes in a completely isolated build tree
(build/vermeer-v57ap/xnu-bringup) without touching any sealed evidence:
  1. DarwinBoot Entry.S: SM8550 PoC cache-clean of DarwinEnter before disabling
     caches/MMU (adapted from UniXNU-fuxi patches/darwinboot/01-entry-poc-clean.patch),
     preserving the full-width top 1/16 GREEN handoff bar.
  2. DarwinBoot.c + UniXNU: K70Progress (01..09 + red E##) + K70OneShot (single
     attempt, cold reset on loader error) + pre-ExitBootServices GetMap refresh
     with 64-descriptor headroom.
  3. ADT: adds missing SM8550/K70 properties (/defaults/vmm-present=1,
     /defaults/sleep-disabled=1, /chosen/kernel-ctrr-to-be-enabled=0) required
     before AMFI / PE_init_iokit / CTRR checks.
  4. XNU kernel copy (from sealed ram-t45, storage hard-disabled): injects
     Stage-1 BLUE bar (_start, MMU off), Stage-2 MAGENTA bar (pre-MMU-enable),
     and auto-resetting K70 panic screen into verified NOP padding.
  5. Safe RAM-only boot-args with sched/irq debug hygiene guards off.

Never flashes, changes slots, touches userdata, or enables internal UFS.
"""
import copy
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace

import display_trace as display
import handoff
import menu_oneshot as oneshot
from diagnostic_kernel import replace_once
from iphone import PROFILE, KIT, check_policies
from migration_guard import LONG
from migration_kernel import DEFAULT as SHORT
from ram_trial import (CONFIG, MACHO, inspect_checkpoint, wrapper)
from unixnu.devicetree import generate
from unixnu.payload import check_args, check_native_root, write_volume
from verify_storage import audit_fileset
from vermeer_firmware import BOARD, clang_bin
from vermeer_map import (ROOT, LAB, PORT, REPORT, TREE, FW, FD, FDT, HW, MEM, DSC, DXE,
                         UPSTREAM, WINDOW, atomic, digest, load, nodes, require, save, sha, toml)
from vermeer_menu import bootimg, inspect_fd, verify_image
from vermeer_payload import parse_adt, policies, trust_bundle, readback

BASE = LAB / 'xnu-bringup'
EFI = BASE / 'firmware'
SHADOW = BASE / 'tree'
OUT = BASE / 'out'
MODFD = EFI / FD.relative_to(FW)
UI = SHADOW / 'package/UniXNUPkg/Library/UniXNULib'
DRIVER = SHADOW / 'drivers/DarwinBoot/DarwinBootPkg/Driver'
PANIC_SRC = PORT / 'k70-panic-screen.c'

PROBED_KERNEL = OUT / 'kernel-probed.macho'
FAT = OUT / 'bringup.fat'
IMAGE = OUT / 'vermeer-xnu-bringup.img'
RESULT = REPORT / 'xnu-bringup-build.json'

TITLE = 'K70 XNU Bringup'
ARGUMENTS = (
    '-v', 'serial=3', 'debug=0x14e', 'use_contiguous_hint=0',
    'kt_fixed_zones=120', '-no_slto_panic',
    'sched_preemption_disable_debug_mode=0',
    'interrupt-masked-debug-mode=0',
)
LINE = check_args(ARGUMENTS)
CONFIG_DATA = f"""version = 1
[boot]
timeout = 4
default = "xnu"
[kits]
autoload = false
[[entry]]
id = "xnu"
title = "{TITLE}"
type = "xnu"
path = "Payloads/kernel.macho"
args = "{LINE}"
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

# Full-width 1/16 horizontal colour bars below DarwinBoot's top GREEN bar.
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


def entry_s_patch(src):
    """Add SM8550 PoC cache-clean of DarwinEnter before disabling caches/MMU."""
    src = replace_once(src, 'ASM_FUNC(DarwinEnter)\n', 'ASM_FUNC(DarwinEnter)\n.Ldarwin_enter_start:\n')
    anchor = '  ic iallu\n  dsb sy\n  isb\n  mrs x4, sctlr_el1\n'
    clean = (
        '  ic iallu\n  dsb sy\n  isb\n'
        '  // Ensure DarwinEnter instructions reach PoC before disabling caches/MMU (SM8550).\n'
        '  adr x7, .Ldarwin_enter_start\n'
        '  adr x8, .Ldarwin_enter_end\n'
        '  sub x9, x6, #1\n'
        '  bic x7, x7, x9\n'
        '5:\n'
        '  dc cvac, x7\n'
        '  add x7, x7, x6\n'
        '  cmp x7, x8\n'
        '  b.lo 5b\n'
        '  dsb sy\n'
        '  mrs x4, sctlr_el1\n'
    )
    src = replace_once(src, anchor, clean)
    require(src.endswith('  br x1\n'), 'unexpected Entry.S tail')
    return src + '.Ldarwin_enter_end:\n'


def darwinboot_patch(src):
    """Apply K70Progress stage codes plus pre-ExitBootServices GetMap refresh."""
    src = display.loader_patch(src)
    src = replace_once(
        src,
        '    *Capacity = *Size + 32 * sizeof (EFI_MEMORY_DESCRIPTOR);\n',
        '    *Capacity = *Size + 64 * sizeof (EFI_MEMORY_DESCRIPTOR);\n',
    )
    old_loop = (
        '  for (Attempt = 0; Attempt < 3; Attempt++) {\n'
        '    MapSize = Capacity;\n'
        '    Status = gBS->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);\n'
        '    if (EFI_ERROR (Status)) {\n'
        '      if (Attempt == 0) { goto Fail; }\n'
        '      CpuDeadLoop ();\n'
        '    }\n'
    )
    new_loop = (
        '  for (Attempt = 0; Attempt < 3; Attempt++) {\n'
        '    if (Attempt == 0) {\n'
        '      Status = GetMap (&Map, &Capacity, &MapSize, &Key, &Stride);\n'
        '    } else {\n'
        '      MapSize = Capacity;\n'
        '      Status = gBS->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);\n'
        '    }\n'
        '    if (EFI_ERROR (Status)) {\n'
        '      if (Attempt == 0) { goto Fail; }\n'
        '      CpuDeadLoop ();\n'
        '    }\n'
    )
    src = replace_once(src, old_loop, new_loop)
    after = src.split('  Status = gBS->ExitBootServices (mImage, Key);', 1)[1].split('Fail:\n', 1)[0]
    require('K70Mark' not in after and 'DarwinEnter (' in after, 'handoff invariant broken')
    return src


def sync_sources():
    require(not BASE.is_symlink() and BASE.resolve().parent == LAB.resolve(), 'unsafe build dir')
    for src, dest in [
        (FW, EFI),
        (display.MENU_PKG, SHADOW / 'package/UniXNUPkg'),
        (handoff.CODE.parent.parent, SHADOW / 'drivers/DarwinBoot'),
    ]:
        require(not dest.is_symlink() and dest.resolve().is_relative_to(BASE.resolve()), 'unsafe shadow dir')
        dest.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ['/usr/bin/rsync', '-a', '--delete', '--exclude=.git', '--exclude=__pycache__',
             '--exclude=/Build', str(src.resolve()) + '/', str(dest) + '/'],
            check=True,
        )


def stage_firmware():
    require(sha(FD) == load(REPORT / 'vermeer-firmware.json')['fd_sha256'], 'baseline FD mismatch')
    require(all(sha(EFI / p) == sha(FW / p) for p in (MEM, DSC, DXE)), 'baseline board source mismatch')
    diff = ''
    patches = [
        (display.LIB, UI, 'Boot.c', display.ui_patch),
        (display.LIB, UI, 'Main.c', oneshot.main_source),
        (display.LIB, UI, 'Menu.c', oneshot.menu_source),
        (handoff.CODE, DRIVER, 'DarwinBoot.c', darwinboot_patch),
        (handoff.CODE, DRIVER, 'Entry.S', entry_s_patch),
    ]
    for orig, dest, name, fn in patches:
        require(not dest.is_symlink() and dest.resolve().is_relative_to(SHADOW.resolve()), 'unsafe dest')
        before = (orig / name).read_text()
        after = fn(before)
        atomic(dest / name, after.encode())
        diff += ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                             'a/' + name, 'b/' + name))
    for folder in (UI, DRIVER):
        atomic(folder / 'K70Progress.h', display.PROGRESS.read_bytes())
    atomic(UI / 'K70OneShot.h', oneshot.HEADER.read_bytes())
    atomic(BASE / 'bringup-uefi.patch', diff.encode())
    print('PASS staged isolated UEFI sources (PoC clean + GetMap + K70Progress + K70OneShot)', flush=True)


def build_firmware():
    spec = toml(BOARD / 'board.toml')['firmware']
    defs = load(REPORT / 'vermeer-firmware.json')['defines']
    require(defs['MEMORY_PROTECTION'] == 'TRUE' and defs['ENABLE_SECUREBOOT'] == '1', 'firmware flags')
    conf = BASE / 'conf'
    conf.mkdir(exist_ok=True)
    edk = EFI / 'Mu_Basecore'
    tools = edk / 'BaseTools'
    for name in ('target', 'tools_def', 'build_rule'):
        shutil.copyfile(tools / 'Conf' / (name + '.template'), conf / (name + '.txt'))
    packages = ':'.join(item.format(uefi=EFI, edk2=edk, tree=SHADOW) for item in spec['packages'])
    epoch = subprocess.check_output(['git', '-C', UPSTREAM, 'log', '-1', '--format=%ct'], text=True).strip()
    env = dict(
        os.environ,
        WORKSPACE=str(EFI),
        EDK_TOOLS_PATH=str(tools),
        CONF_PATH=str(conf),
        PACKAGES_PATH=packages,
        PYTHON_COMMAND='python3',
        CLANG_BIN=clang_bin(LAB / 'toolchain'),
        SOURCE_DATE_EPOCH=epoch,
        PATH=os.pathsep.join([str(tools / 'Source/C/bin'), str(tools / 'BinWrappers/PosixLike'), os.environ['PATH']]),
    )
    args = ['build', '-p', spec['dsc'], '-a', 'AARCH64', '-b', 'DEBUG', '-t', 'CLANGPDB', '-n', '6']
    for k, v in defs.items():
        args.extend(['-D', k + '=' + v])
    subprocess.run(args, cwd=EFI, env=env, check=True)
    require(MODFD.stat().st_size == FD.stat().st_size and sha(MODFD) != sha(FD), 'unexpected FD output')
    print('PASS compiled bring-up UEFI FD', sha(MODFD), flush=True)


def verify_darwinboot_binary():
    """Disassemble built DarwinBoot.efi and verify green bar + PoC dc cvac before SCTLR_EL1 clear."""
    efi_path = MODFD.parent.parent / 'AARCH64/DarwinBoot.efi'
    dis = subprocess.check_output(['llvm-objdump', '-d', str(efi_path)], text=True)
    # Locate the unique br x1 instruction (exact end of DarwinEnter).
    lines = dis.splitlines()
    hits = [i for i, l in enumerate(lines) if l.rstrip().endswith('\tbr\tx1')]
    require(len(hits) == 1, 'expected unique br x1 in DarwinBoot.efi: ' + str(hits))
    idx = hits[0]
    window = '\n'.join(lines[max(0, idx - 55):idx + 1]).lower()
    require('dc\tcivac' in window, 'missing kernel window dc civac')
    require('ic\tiallu' in window, 'missing ic iallu')
    require('dc\tcvac' in window, 'missing SM8550 PoC dc cvac self-clean!')
    require('tlbi\tvmalle1' in window and 'br\tx1' in window, 'missing MMU off / branch to XNU')
    require('#0xff00' in window, 'missing DarwinEnter green handoff bar')
    # Verify dc cvac occurs AFTER ic iallu and BEFORE msr sctlr_el1.
    pos_ic = window.index('ic\tiallu')
    pos_cvac = window.index('dc\tcvac')
    pos_sctlr = window.index('msr\tsctlr_el1')
    require(pos_ic < pos_cvac < pos_sctlr, 'wrong instruction ordering for PoC clean')
    print('PASS disassembled DarwinBoot.efi: green bar + dc civac + ic iallu + PoC dc cvac + MMU off verified')
    return {'efi_sha256': sha(efi_path), 'poc_clean_verified': True, 'green_bar_verified': True}


def check_firmware_modules():
    base_mods, base_map = inspect_fd(FD.read_bytes())
    new_mods, new_map = inspect_fd(MODFD.read_bytes())
    require(base_mods.keys() == new_mods.keys() and len(new_mods) == 7 and base_map == new_map,
            'UEFI module layout or static memory map drifted')
    changed = {}
    for name in sorted(base_mods):
        rel = FD.parent.parent.relative_to(FW) / 'AARCH64' / (name + '.efi')
        orig = (FW / rel).read_bytes()
        cur = (EFI / rel).read_bytes()
        require(digest(orig) == base_mods[name]['sha256'] and digest(cur) == new_mods[name]['sha256'],
                'embedded module digest mismatch: ' + name)
        a, b = display.text_section(orig), display.text_section(cur)
        if name in ('DarwinBoot', 'UniXNU'):
            require(len(b) >= len(a) and a != b, 'missing instrumented code in ' + name)
            changed[name] = 'instrumented bring-up code'
        elif name == 'Fat':
            require(len(a) == len(b), 'unexpected Fat .text size')
            changed[name] = 'same .text size (shadow path offset)'
        else:
            require(a == b, 'unexpected .text drift in ' + name)
            changed[name] = 'identical .text'
    return {'modules': new_mods, 'memory_map_sha256': new_map, 'code_comparison': changed}


def patch_kernel_copy(src_kernel, dst_kernel, selected=LONG):
    """Patch a COPY of ram-t45/ram-check kernel with Stage 1 BLUE, Stage 2 MAGENTA, and auto-resetting panic screen."""
    raw = bytearray(src_kernel.read_bytes())
    require(digest(bytes(raw)) == load(REPORT / f'iphone-prelink-{selected.tag}.json')['sha256'], 'source kernel pin mismatch')
    native = load(REPORT / 'vermeer-native.json')
    require(audit_fileset(bytes(raw), native)['returns_false_before_io'], 'source UFS gate open')

    # Parse Mach-O segments and symbols via UniXNU-ios patcher helpers.
    sys.path.insert(0, str(ROOT / 'src/UniXNU-ios/scripts'))
    import importlib.util
    spec = importlib.util.spec_from_file_location('xnu_probe', ROOT / 'src/UniXNU-ios/scripts/patch-xnu-entry-probe.py')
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

    require(word(entry_va) == probe.branch(entry_va, start_first_cpu), 'unexpected _LowResetVectorEnd branch')
    require(word(mmu_va) == 0xD5181000, 'unexpected SCTLR_EL1 enable insn')

    # Verify padding cave from entry_va+8 .. PANIC_CAVE_END is pure AArch64 NOP (0xd503201f).
    cave1 = entry_va + 8          # 0x...490, 0x50 bytes
    cave2 = cave1 + 0x50          # 0x...4e0, 0x50 bytes
    panic_cave = cave2 + 0x50     # 0x...530 .. 0x...ff0 (0xac0 = 2752 bytes)
    cave_end = probe.PANIC_CAVE_END
    pad_slice = raw[probe.file_offset(cave1):probe.file_offset(cave_end)]
    require(len(pad_slice) % 4 == 0 and all(w == 0xD503201F for (w,) in struct.iter_unpack('<I', pad_slice)),
            'expected pure NOP padding in reset vector cave')

    src1 = '.text\n.global _start\n_start:\n' + BAND_PAINT.format(args='x0', band=1, lo='0x00FF', hi='0xFF00') + '  b target\n'
    src2 = '.text\n.global _start\n_start:\n' + BAND_PAINT.format(args='x20', band=2, lo='0x00FF', hi='0xFFFF') + '  msr SCTLR_EL1, x0\n  b target\n'

    with tempfile.TemporaryDirectory(dir=BASE) as tmpdir:
        tmp = Path(tmpdir)
        old_uefi = os.environ.get('UNIXNU_UEFI')
        os.environ['UNIXNU_UEFI'] = str(FW)
        try:
            code1 = probe.assemble(src1, cave1, {'target': start_first_cpu}, tmp)
            code2 = probe.assemble(src2, cave2, {'target': mmu_va + 4}, tmp)
            require(len(code1) <= 0x50 and len(code2) <= 0x50, f'band code too big: {len(code1)}, {len(code2)}')
            pcode, pload, pentry = probe.assemble_c(PANIC_SRC, panic_cave, tmp, names)
            pcommon = probe.panic_common_entry(tmp, pcode, pload)
        finally:
            if old_uefi is None:
                os.environ.pop('UNIXNU_UEFI', None)
            else:
                os.environ['UNIXNU_UEFI'] = old_uefi

    require(pload >= panic_cave and pload + len(pcode) <= cave_end,
            f'panic screen overflows cave: {hex(pload)} + {hex(len(pcode))} > {hex(cave_end)}')

    raw[probe.file_offset(cave1):probe.file_offset(cave1) + len(code1)] = code1
    raw[probe.file_offset(cave2):probe.file_offset(cave2) + len(code2)] = code2
    raw[probe.file_offset(pload):probe.file_offset(pload) + len(pcode)] = pcode
    struct.pack_into('<I', raw, probe.file_offset(entry_va), probe.branch(entry_va, cave1))
    struct.pack_into('<I', raw, probe.file_offset(mmu_va), probe.branch(mmu_va, cave2))
    struct.pack_into('<I', raw, probe.file_offset(panic_va), probe.branch(panic_va, pentry))
    struct.pack_into('<I', raw, probe.file_offset(common_va), probe.branch(common_va, pcommon))

    patched = bytes(raw)
    atomic(dst_kernel, patched)

    # Re-verify ALL invariants on the patched kernel copy!
    require(audit_fileset(patched, native)['returns_false_before_io'], 'patched kernel broke UFS gate')
    check_native_root(dst_kernel, ARGUMENTS)
    ckpt = inspect_checkpoint(dst_kernel, True, selected)
    subprocess.run([sys.executable, ROOT / 'src/UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py', dst_kernel], check=True)
    print(f'PASS patched kernel copy ({selected.marker}): BLUE@{hex(cave1)} ({len(code1)}B), MAGENTA@{hex(cave2)} ({len(code2)}B), '
          f'PANIC@{hex(pentry)} ({len(pcode)}B / {hex(cave_end - panic_cave)}B), UFS gate & {selected.marker} checkpoint intact')
    return dict(
        source_sha256=sha(src_kernel),
        patched_sha256=sha(dst_kernel),
        panic_source_sha256=sha(PANIC_SRC),
        stage1_blue_va=hex(cave1),
        stage1_bytes=len(code1),
        stage2_magenta_va=hex(cave2),
        stage2_bytes=len(code2),
        panic_screen_va=hex(pentry),
        panic_common_va=hex(pcommon),
        panic_screen_bytes=len(pcode),
        cave_capacity_bytes=cave_end - panic_cave,
        checkpoint=ckpt,
        native_storage_closed=True,
    )


def assemble_fixed_adt():
    """Generate K70/v57ap ADT including SM8550-required vmm-present, sleep-disabled, and CTRR-off."""
    cfg = copy.deepcopy(PROFILE)
    cfg['payload']['adt']['owned_memory_size'] = hex(handoff.WINDOW_SIZE)
    cfg.setdefault('adt', {}).setdefault('defaults', {}).setdefault('u32', {})
    cfg['adt']['defaults']['u32']['vmm-present'] = 1
    cfg['adt']['defaults']['u32']['sleep-disabled'] = 1
    cfg['adt'].setdefault('chosen', {}).setdefault('u32', {})
    cfg['adt']['chosen']['u32']['kernel-ctrr-to-be-enabled'] = 0
    require(sha(HW) == load(REPORT / 'vermeer-board.json')['xnu_dtb_sha256'], 'hardware DTB changed')
    data = generate(HW, cfg, trust=True, root_policies=True, data=False)
    validate_fixed_adt(data)
    return data


def validate_fixed_adt(b):
    d = parse_adt(b)
    read = lambda p, k: int.from_bytes(d[p][k], 'little')
    require(d['']['model'] == b'iPhone18,3\0' and d['']['target-sub-type'] == b'V57AP\0', 'wrong model')
    require((read('/chosen', 'dram-base'), read('/chosen', 'dram-size')) == WINDOW, 'wrong DRAM window')
    require(read('/chosen', 'darwinboot-memory-size') == handoff.WINDOW_SIZE, 'wrong owned_memory_size')
    require(read('/chosen', 'kernel-ctrr-to-be-enabled') == 0, 'missing kernel-ctrr-to-be-enabled=0')
    require(read('/defaults', 'vmm-present') == 1, 'missing /defaults/vmm-present=1')
    require(read('/defaults', 'sleep-disabled') == 1, 'missing /defaults/sleep-disabled=1')
    require(read('/chosen', 'amfi-only-platform-code') == 1 and len(d['/chosen']['random-seed']) == 256, 'chosen')
    require(d['/chosen/memory-map'] == {'name': b'memory-map\0', 'RootPolicies': bytes(16), 'TrustCache': bytes(16)}, 'mmap')
    require([k for k in d if k.startswith('/arm-io/')] == ['/arm-io/intc'] and d['/psci']['method'] == b'smc\0', 'isolation')
    return dict(
        adt_nodes=len(d),
        vmm_present=1,
        sleep_disabled=1,
        kernel_ctrr_to_be_enabled=0,
        dram_base=hex(WINDOW[0]),
        dram_size=hex(WINDOW[1]),
        owned_memory_size=hex(handoff.WINDOW_SIZE),
    )


def simulate_host(data, fat_report):
    """Run actual patched UniXNU + patched DarwinBoot.c + K70Progress.h on macOS against exact FAT members."""
    import menu_dispatch as md
    code = (PORT / 'host-darwinboot.c').read_text()

    def once(old, new):
        nonlocal code
        require(code.count(old) == 1, 'host fixture drift: ' + old)
        code = code.replace(old, new)

    once('static const char *members[]=', '''extern void K70ReadConfig(EFI_HANDLE);
extern EFI_STATUS K70Dispatch(void);
static unsigned expose;
static const char *members[]=''')
    once('"kernel.macho.vroot"};', '"kernel.macho.vroot","unixnu.toml"};')
    once('contents[4];', 'contents[5];')
    once('lengths[4];', 'lengths[5];')
    once('(void)id;(void)registration;(void)out;return EFI_NOT_FOUND;', '''(void)registration;
    if(expose && id==&gUniXNULoaderProtocolGuid){*out=&mLoader;return EFI_SUCCESS;}
    return EFI_NOT_FOUND;''')
    once('    if(!strcmp(tmp,"kernel.macho.gpuaddon")) return EFI_NOT_FOUND;', r'''
    const char *prefix="\\EFI\\UniXNU\\Payloads\\";
    if(!strcmp(tmp,"\\EFI\\UniXNU\\unixnu.toml")){
        *out=&opened; current=4; return EFI_SUCCESS;
    }
    assert(strncmp(tmp,prefix,strlen(prefix))==0);
    memmove(tmp,tmp+strlen(prefix),strlen(tmp+strlen(prefix))+1);
    if(!strcmp(tmp,"kernel.macho.gpuaddon")) return EFI_NOT_FOUND;''')
    once('    UNIXNU_LOADER_BOOT_REQUEST request={.Volume=&volume,.KernelPath=L"kernel.macho",.BootArgs=L"-v"};', '')
    once('return mLoader.Boot(&mLoader,&request);', 'return K70Dispatch();')
    once('for(unsigned i=0;i<4;i++) {\n        FILE *f=', 'for(unsigned i=0;i<5;i++) {\n        FILE *f=')
    once('for(unsigned i=0;i<4;i++) free(contents[i]);', 'for(unsigned i=0;i<5;i++) free(contents[i]);')
    once('    exception_level=8;', '''    K70ReadConfig(&volume);
    assert(attempt()==EFI_UNSUPPORTED && !exits);
    puts("PASS missing loader protocol refused before handoff");
    expose=1;
    exception_level=8;''')
    require(code.count('"-v"') == 2, 'command line checks')
    code = code.replace('"-v"', json.dumps(LINE))
    code = code.replace('static EFI_STATUS attempt(void) {', '#include "host-display-check.h"\nstatic EFI_STATUS attempt(void) {')
    code = code.replace('K70ReadConfig(&volume);', 'K70ReadConfig(&volume); start_trace();')
    code = code.replace('assert(successful);free(final_map);', 'assert(successful);finish_trace();free(final_map);')

    dispatch_c = (PORT / 'menu-dispatch.c').read_text()
    dispatch_c = replace_once(dispatch_c, 'L"K70 RAM Console Test"', f'L"{TITLE}"')

    edk = FW / 'Mu_Basecore/MdePkg/Include'
    sparse = LONG.stage / 'drivers/RamBlock'
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        tmp = Path(folder)
        src = tmp / 'harness.c'
        disp = tmp / 'menu-dispatch.c'
        atomic(src, code.encode())
        atomic(disp, dispatch_c.encode())
        exe = tmp / 'bringup-sim'
        obj = tmp / 'ramdisk.o'
        subprocess.run(['clang++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', sparse, '-c',
                        PORT / 'host-ramdisk.cpp', '-o', obj], check=True)
        args = ['clang', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror', '-DMDEPKG_NDEBUG', '-fshort-wchar',
                '-ffunction-sections', '-fdata-sections', '-Wl,-dead_strip']
        for path in (edk, edk / 'AArch64', LONG.stage / '.cache/xnu-work/pexpert', DRIVER, PORT,
                     SHADOW / 'package/UniXNUPkg/Include', UI):
            args += ['-I', path]
        args += ['-I/opt/homebrew/opt/libpng/include', '-L/opt/homebrew/opt/libpng/lib', '-lpng']
        subprocess.run([*args, src, disp, UI / 'Toml.c', UI / 'Volume.c', UI / 'Kext.c', obj, '-o', exe], check=True)
        for name, blob in data.items():
            atomic(tmp / Path(name).name, blob)
        log = subprocess.check_output([exe], cwd=tmp, timeout=35, text=True)
    require('PASS TryVolume and ApplyRoot:' in log and 'PASS boot_args 18 fields' in log
            and '12 decoded error panels, all nine stages' in log
            and f"HANDOFF {fat_report['segments']} {fat_report['bootstrap_bytes']} {fat_report['window_bytes']} 18432000 2" in log
            and 'stopped at DarwinEnter, no guest executed' in log, 'host simulation failed:\n' + log)
    print(log, end='')
    return dict(host_only=True, simulated_efi=True, all_nine_stages_and_12_errors=True,
                output=log.strip().splitlines())


def check_config_data(raw):
    entries = [
        dict(id='xnu', type='xnu', title=TITLE, path='Payloads/kernel.macho', args=LINE),
        dict(id='reset', type='action', title='Restart', action='reset'),
        dict(id='shutdown', type='action', title='Power off', action='shutdown'),
    ]
    require(raw == CONFIG_DATA and tomllib.loads(raw.decode()) == dict(
        version=1, boot=dict(timeout=4, default='xnu'), kits=dict(autoload=False), entry=entries),
        'unexpected menu config')
    for bad in (b'ufs', b'partition', b'root=', b'initrd', b'install', b'data-reset'):
        require(bad not in raw, 'forbidden config keyword: ' + bad.decode())


def pack_all(recheck=False, selected=LONG):
    check_policies()
    OUT.mkdir(parents=True, exist_ok=True)
    check_config_data(CONFIG_DATA)
    dis_proof = verify_darwinboot_binary()
    fw_proof = check_firmware_modules()

    is_short = (selected.seconds == 12)
    probed = OUT / ('kernel-probed-c12.macho' if is_short else 'kernel-probed.macho')
    fat_out = OUT / ('bringup-c12.fat' if is_short else 'bringup.fat')
    img_out = OUT / ('vermeer-xnu-bringup-c12.img' if is_short else 'vermeer-xnu-bringup.img')
    res_out = REPORT / ('xnu-bringup-build-c12.json' if is_short else 'xnu-bringup-build.json')

    src_kernel = ROOT / 'build/iphone-prelink' / selected.tag / 'kernel.experimental.macho'
    if not recheck:
        kproof = patch_kernel_copy(src_kernel, probed, selected=selected)
    else:
        require(probed.is_file(), 'missing probed kernel')
        native = load(REPORT / 'vermeer-native.json')
        require(audit_fileset(probed.read_bytes(), native)['returns_false_before_io'], 'UFS gate')
        kproof = load(res_out)['kernel']
        require(sha(probed) == kproof['patched_sha256'], 'probed kernel drifted')

    with tempfile.TemporaryDirectory(dir=OUT) as scratch:
        tmp = Path(scratch)
        trust, trust_entries = trust_bundle(tmp)
        vroot = policies()
        if recheck:
            volume = fat_out
            data = readback(volume)
            require(data[CONFIG] == CONFIG_DATA and data[MACHO] == probed.read_bytes()
                    and data[MACHO + '.trustcache'] == trust and data[MACHO + '.vroot'] == vroot,
                    'FAT member drift')
            adt_info = validate_fixed_adt(data[MACHO + '.adt'])
        else:
            adt = assemble_fixed_adt()
            adt_info = validate_fixed_adt(adt)
            intended = {
                CONFIG: CONFIG_DATA,
                MACHO: probed.read_bytes(),
                MACHO + '.adt': adt,
                MACHO + '.vroot': vroot,
                MACHO + '.trustcache': trust,
            }
            stage = tmp / 'in'
            for name, blob in intended.items():
                atomic(stage / name, blob)
            for item in [stage, *stage.rglob('*')]:
                os.utime(item, (1704067200, 1704067200))
            volume = tmp / 'bringup.fat'
            write_volume(stage, volume, 'K70BRING', 96)
            data = readback(volume)
            require(data == intended, 'FAT readback differs')

        check_config_data(data[CONFIG])
        mem_proof = handoff.verify(data[MACHO], data[MACHO + '.adt'], data[MACHO + '.trustcache'], data[MACHO + '.vroot'])
        require(mem_proof['segments'] == 10 and mem_proof['map_orderings'] == 120
                and mem_proof['window_bytes'] == 1 << 30 and mem_proof['low_only_rejected'], 'memory model')
        sim_proof = simulate_host(data, mem_proof)

        ctx = SimpleNamespace(board={'firmware': {'config': 'vermeer'}}, tree=TREE, work=tmp)
        menu_img = tmp / 'menu/menu.img'
        bootimg.build(ctx, EFI, MODFD, FDT, output=menu_img)
        verify_image(menu_img.read_bytes(), MODFD.read_bytes(), FDT.read_bytes())

        first = img_out if recheck else tmp / 'first/boot.img'
        second = tmp / 'second/boot.img'
        for target in ([second] if recheck else [first, second]):
            bootimg.build(ctx, EFI, MODFD, FDT, ramdisk=volume, output=target)
        require(sha(first) == sha(second), 'non-reproducible boot image')
        wrapper(first.read_bytes(), volume.read_bytes(), menu_img.read_bytes())
        require(first.stat().st_size <= 805306368, 'exceeds K70 fastboot max-download-size')

        report = dict(
            file=str(img_out.relative_to(ROOT)),
            bytes=first.stat().st_size,
            sha256=sha(first),
            fat_file=str(fat_out.relative_to(ROOT)),
            fat_bytes=volume.stat().st_size,
            fat_sha256=sha(volume),
            fd_sha256=sha(MODFD),
            dtb_sha256=sha(FDT),
            uefi_patch_sha256=sha(BASE / 'bringup-uefi.patch'),
            menu_title=TITLE,
            kernel_args=LINE,
            trust_entries=trust_entries,
            members={k: digest(v) for k, v in sorted(data.items())},
            adt=adt_info,
            handoff=mem_proof,
            darwinboot_disasm=dis_proof,
            firmware=fw_proof,
            kernel=kproof,
            host_sim=sim_proof,
            double_pack_identical=True,
            allow_flash=False,
            internal_storage_enabled=False,
            userspace_supported=False,
            host_verified=True,
        )
        if recheck:
            require(load(res_out) == report, 'verify mismatch vs recorded report')
        else:
            first.chmod(0o400)
            volume.chmod(0o400)
            first.replace(img_out)
            volume.replace(fat_out)
            save(res_out, report)
        print('PASS bring-up image ready & verified:', report['bytes'], 'bytes,', report['sha256'])
        return report


if __name__ == '__main__':
    os.umask(0o077)
    cmd = sys.argv[1:]
    selected = LONG
    if cmd[:1] == ['--short']:
        selected = SHORT
        cmd = cmd[1:]
    if cmd == ['build']:
        sync_sources()
        stage_firmware()
        build_firmware()
        pack_all(recheck=False, selected=selected)
    elif cmd == ['pack']:
        pack_all(recheck=False, selected=selected)
    elif cmd == ['verify']:
        pack_all(recheck=True, selected=selected)
    else:
        raise SystemExit('usage: xnu_bringup.py [--short] build|pack|verify')
