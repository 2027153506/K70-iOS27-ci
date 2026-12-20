#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build build/k70-touch-hid/libK70TouchHid.a for Redmi K70 (vermeer) on V57AP iOS 27 (24A446).

M1 scope:
  - NativeHidInput (from local src/vermeer-macos-reference/drivers/ShengHidInput/NativeHidInput.cpp,
    patched in staging with K70 1440x3200 edge thresholds), bound to V57AP 24A446 IOHIDDevice PAC vtable.
  - K70HidButtons (IOHIDEventService subclass), bound to V57AP 24A446 IOHIDEventService PAC vtable.
  - K70HidInputProbe.cpp, K70TouchProbe.cpp, Goodix9916Core.c, QcomGeniSpi (GeniSpi.c), QcomRpmh.c.
  - K70ButtonProbe.cpp, K70HapticsProbe.cpp, K70Backlight.cpp (late-init), K70BacklightProbe.cpp.
  - K70Stubs.c (weak-overridable strong stubs for M2-M6 hooks).
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT = Path.cwd().resolve()
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or Path(__file__).resolve().parents[1]).resolve()
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'kits/XnuPrelink'))

from kernel_target import ARCH, IOS_VERSION, TRIPLE

BUILD = os.environ.get('UNIXNU_IPSW_BUILD') or '24A446'
if ARCH != 'arm64e' or IOS_VERSION.split('.')[0] != '27' or BUILD != '24A446':
    raise SystemExit(f'K70 touch+HID builder supports arm64e iOS 27 (24A446), got {ARCH} {IOS_VERSION} {BUILD}')

OUT = ROOT / 'build/k70-touch-hid'
OUT.mkdir(parents=True, exist_ok=True)
OBJ = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'

HID_ABI_PATH = Path(__file__).resolve().with_name('hid-device-24A446-v57ap.json')
HID_EVENT_ABI_PATH = Path(__file__).resolve().with_name('hid-event-service-24A446-v57ap.json')
LD_ABI_PATH = Path(__file__).resolve().with_name('legacy-display-24A446-v57ap.json')
hid_abi = json.loads(HID_ABI_PATH.read_text())
hid_event_abi = json.loads(HID_EVENT_ABI_PATH.read_text())
ld_abi = json.loads(LD_ABI_PATH.read_text())

PURE_TARGET = int(ld_abi['pure_target'], 16)


def run(cmd, **kw):
    return subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)


def require(v, why):
    if not v:
        raise SystemExit(why)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def discriminator(name):
    mask = (1 << 64) - 1
    rotl = lambda x, b: ((x << b) | (x >> (64 - b))) & mask
    key = bytes([0xb5, 0xd4, 0xc9, 0xeb, 0x79, 0x10, 0x4a, 0x79, 0x6f, 0xec, 0x8b, 0x1b, 0x42, 0x87, 0x81, 0xd4])
    k0, k1 = struct.unpack('<2Q', key)
    v = [0x736f6d6570736575 ^ k0, 0x646f72616e646f6d ^ k1, 0x6c7967656e657261 ^ k0, 0x7465646279746573 ^ k1]

    def rounds(n):
        for _ in range(n):
            v[0] = (v[0] + v[1]) & mask; v[1] = rotl(v[1], 13) ^ v[0]; v[0] = rotl(v[0], 32)
            v[2] = (v[2] + v[3]) & mask; v[3] = rotl(v[3], 16) ^ v[2]
            v[0] = (v[0] + v[3]) & mask; v[3] = rotl(v[3], 21) ^ v[0]
            v[2] = (v[2] + v[1]) & mask; v[1] = rotl(v[1], 17) ^ v[2]; v[2] = rotl(v[2], 32)

    data = name.encode()
    full = len(data) & ~7
    for i in range(0, full, 8):
        m = struct.unpack_from('<Q', data, i)[0]
        v[3] ^= m; rounds(2); v[0] ^= m
    b = len(data) << 56 & mask
    for i, c in enumerate(data[full:]):
        b |= c << (8 * i)
    v[3] ^= b; rounds(2); v[0] ^= b; v[2] ^= 0xff; rounds(4)
    return (v[0] ^ v[1] ^ v[2] ^ v[3]) % 0xffff + 1


def macho(data):
    magic, cpu, _, _, count = struct.unpack_from('<5I', data)
    require(magic == 0xfeedfacf and cpu == 0x100000c, 'arm64e Mach-O object')
    commands, segments, offset = [], [], 32
    for _ in range(count):
        command, size = struct.unpack_from('<2I', data, offset)
        commands.append((command, offset, size))
        if command == 0x19:
            nsects = struct.unpack_from('<I', data, offset + 64)[0]
            sections = []
            for i in range(nsects):
                at = offset + 72 + 80 * i
                va, length, fileoff = struct.unpack_from('<QQI', data, at + 32)
                sections.append({'name': data[at:at + 16].rstrip(b'\0').decode(), 'va': va, 'size': length,
                                 'fileoff': fileoff, 'command_offset': at})
            segments.append({'sections': sections})
        offset += size
    return {'commands': commands, 'segments': segments}


def object_symbols(data):
    commands = macho(data)['commands']
    st = next(p for c, p, _ in commands if c == 2)
    sy, count, strings, _ = struct.unpack_from('<4I', data, st + 8)
    found = []
    for i in range(count):
        ix, kind, _, _, va = struct.unpack_from('<IBBHQ', data, sy + i * 16)
        found.append((data[strings + ix:data.index(b'\0', strings + ix)].decode(), va, kind))
    return found


def object_vtable(data, found, name, count):
    va = next(v for n, v, _ in found if n == name)
    entries = {}
    for segment in macho(data)['segments']:
        for sec in segment['sections']:
            if sec['va'] <= va < sec['va'] + sec['size']:
                ro, rc = struct.unpack_from('<2I', data, sec['command_offset'] + 56)
                for i in range(rc):
                    offset, bits = struct.unpack_from('<2I', data, ro + i * 8)
                    if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                        entries[sec['va'] + offset] = (
                            found[bits & 0xffffff][0],
                            struct.unpack_from('<Q', data, sec['fileoff'] + offset)[0],
                        )
    return [entries.get(va + 16 + i * 8) for i in range(count)]


def compile_from_record(rec, src, dst, extra=(), is_cpp=True):
    cmd, args, i = [], rec['arguments'], 0
    while i < len(args):
        value = args[i]
        if value == rec['file']:
            cmd.append(str(src))
        elif value == '-o':
            cmd += ['-o', str(dst)]
            i += 1
        elif value in ('-MF', '-MT', '-MJ'):
            i += 1
        elif value == '-Xclang' and i + 1 < len(args) and args[i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W'):
            cmd.append(value)
        i += 1
    cmd += ['-Os', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-mgeneral-regs-only']
    if is_cpp:
        cmd += ['-Wno-c99-designator', '-Wno-reorder-init-list',
                '-Wno-deprecated-enum-enum-conversion', '-Wno-unnecessary-virtual-specifier']
    cmd += ['-I', str(ROOT / '.cache/xnu-work/osfmk'), *[str(x) for x in extra]]
    run(cmd, cwd=rec['directory'])


def bind_hid_abi(obj_path, abi, expected_vtable, base_token, data_syms, stem_prefix, ios_sdk):
    slide = int(abi['collection_slide'], 16)
    slots = [(int(t, 16), int(d, 16)) for t, d in abi['slots']]
    pure = {i for i, (t, _) in enumerate(slots) if t == PURE_TARGET}
    bindings = {n: int(v, 16) + slide for n, v in abi['bindings'].items()}
    by_diversity = {}
    for i, (_, d) in enumerate(slots):
        by_diversity.setdefault(d, []).append(i)

    raw = obj_path.read_bytes()
    found = object_symbols(raw)
    vtables = [n for n, _, k in found if n.startswith('__ZTV') and k != 1 and '9MetaClassE' not in n]
    require(vtables == [expected_vtable], f'unexpected HID vtables in {obj_path.name}: {vtables}')

    slot_of = {}
    for vt_name in vtables:
        for i, entry in enumerate(object_vtable(raw, found, vt_name, len(slots))):
            if entry and base_token in entry[0]:
                require(slot_of.setdefault(entry[0], i) == i, f'{entry[0]}: one slot in vtable')
    for name in sorted({n for n, _, k in found if k == 1 and base_token in n} - set(bindings)):
        if name in slot_of:
            slot = slot_of[name]
        else:
            matches = by_diversity.get(discriminator(name[1:]), [])
            require(len(matches) == 1, f'{name}: one original {base_token} slot with its discriminator')
            slot = matches[0]
        require(slot not in pure, f'{name}: not an abstract original slot')
        bindings[name] = slots[slot][0] + slide

    for vt_name in vtables:
        entries = object_vtable(raw, found, vt_name, len(slots))
        require(all(entries), f'{vt_name}: at least {len(slots)} {base_token} entries')
        for i, (name, word) in enumerate(entries):
            require(
                word >> 63 and (word >> 48) & 1 and ((word >> 49) & 3) == 0 and ((word >> 32) & 0xffff) == slots[i][1],
                f'{vt_name} slot {i} ({name}) signed with original diversity {slots[i][1]:#x}',
            )
            if base_token in name:
                require(bindings.get(name) == slots[i][0] + slide, f'{vt_name} slot {i} ({name}) matches original entry')

    asm_text, asm_addresses = '.text\n.p2align 2\n', ''
    for name, va in sorted(bindings.items()):
        if name in data_syms:
            asm_addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
        else:
            asm_addresses += f'.globl {name}.original\n.set {name}.original, {va:#x}\n'
            asm_text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
    (OUT / f'{stem_prefix}-bindings.S').write_text(asm_text)
    (OUT / f'{stem_prefix}-addresses.S').write_text(asm_addresses)
    objs = []
    for suffix in ('bindings', 'addresses'):
        stem = f'{stem_prefix}-{suffix}'
        run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', ios_sdk, '-c', OUT / (stem + '.S'), '-o', OUT / (stem + '.o')])
        objs.append(OUT / (stem + '.o'))
    return bindings, slots, objs


def main():
    cxx_rec = json.loads((OBJ / 'iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
    c_rec = json.loads((OBJ / 'osfmk/DEVELOPMENT/startup.o.json').read_text().strip().rstrip(','))
    bsd_rec = json.loads((OBJ / 'bsd/DEVELOPMENT/kern_exec.o.json').read_text().strip().rstrip(','))

    repo_root = Path(os.environ.get('K70_REPO_ROOT') or '/Volumes/data/dev/K70-iOS27').resolve()
    hid_refer = Path(os.environ.get('K70_IOHID_DIR') or repo_root / 'src/UniXNU/out/feeds/IOHIDFamily-f53ac321').resolve()
    sheng_hid_refer = Path(os.environ.get('K70_SHENG_HID_DIR') or repo_root / 'src/vermeer-macos-reference/drivers/ShengHidInput').resolve()
    geni_spi_dir = Path(os.environ.get('K70_GENI_SPI_DIR') or repo_root / 'src/UniXNU/drivers/QcomGeniSpi').resolve()
    for p, label in (
        (hid_refer / 'IOHIDFamily/IOHIDDevice.h', 'IOHIDFamily'),
        (sheng_hid_refer / 'NativeHidInput.cpp', 'ShengHidInput'),
        (geni_spi_dir / 'GeniSpi.c', 'QcomGeniSpi'),
    ):
        require(p.is_file(), f'missing required source {p} ({label})')

    macos_sdk = Path(run(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], text=True).strip())
    ios_sdk = Path(run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip())
    include = OUT / 'headers/include'
    if include.exists():
        shutil.rmtree(include)
    for src_dir, rel in (
        (hid_refer / 'IOHIDFamily', 'IOKit/hid'),
        (hid_refer / 'IOHIDSystem/IOKit/hidsystem', 'IOKit/hidsystem'),
    ):
        dst_dir = include / rel
        dst_dir.mkdir(parents=True, exist_ok=True)
        for h in sorted(src_dir.glob('*.h')):
            shutil.copyfile(h, dst_dir / h.name)
    shutil.copyfile(macos_sdk / 'usr/include/TargetConditionals.h', include / 'TargetConditionals.h')
    sdk_kernel = macos_sdk / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers'

    # Stage NativeHidInput.cpp with Redmi K70 (1440x3200 @3x portrait) edge gesture thresholds:
    # 96 px (32 pt) horizontal back-swipe and vertical Home/Control-Center edge.
    nhi_src_text = (sheng_hid_refer / 'NativeHidInput.cpp').read_text()
    old_edge = 'static const int32_t kEdgeX=48*65536/3048,kEdgeY=48*65536/2032;'
    new_edge = 'static const int32_t kEdgeX=96*65536/1440,kEdgeY=96*65536/3200;'
    require(old_edge in nhi_src_text, 'NativeHidInput.cpp missing expected kEdgeX/kEdgeY line')
    # Also remove weak_import from native_touch_set_sink / native_buttons_set_sink since we always link strong definitions
    nhi_src_text = nhi_src_text.replace(old_edge, new_edge, 1)
    old_touch_hid = 'touchEnabled=PE_parse_boot_argn("touch-hid",&touch,sizeof(touch)) && touch==1;'
    new_touch_hid = 'touch=1;PE_parse_boot_argn("touch-hid",&touch,sizeof(touch));touchEnabled=(touch==1);'
    require(old_touch_hid in nhi_src_text, 'NativeHidInput.cpp missing expected touch-hid line')
    nhi_src_text = nhi_src_text.replace(old_touch_hid, new_touch_hid, 1)
    nhi_src_text = nhi_src_text.replace(' __attribute__((weak_import));', ';')
    report_hook='        native_hid_input_observed(6,result);'
    require(nhi_src_text.count(report_hook)==1 and 'uint32_t before=native_touch_seq;' in nhi_src_text,'touch timing insertion')
    nhi_src_text='extern "C" void k70_hid_timing(unsigned,int);\n'+nhi_src_text.replace(report_hook,'        k70_hid_timing(before,result);\n'+report_hook)
    staged_nhi = OUT / 'NativeHidInput.cpp' 
    staged_nhi.write_text(nhi_src_text)

    nhi_obj = OUT / 'NativeHidInput.o'
    compile_from_record(
        cxx_rec, staged_nhi, nhi_obj,
        extra=['-DNATIVE_HID_SOURCE_API=1', '-I', include, '-idirafter', sdk_kernel],
        is_cpp=True,
    )
    hid_bindings, hid_slots, hid_bind_objs = bind_hid_abi(
        nhi_obj, hid_abi, '__ZTV14NativeHidInput', '11IOHIDDevice',
        {'__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice'}, 'hid', ios_sdk,
    )

    objcopy = shutil.which('llvm-objcopy') or '/opt/homebrew/opt/llvm@22/bin/llvm-objcopy'
    if not Path(objcopy).is_file():
        objcopy = '/opt/homebrew/opt/llvm/bin/llvm-objcopy'
    require(Path(objcopy).is_file(), f'missing llvm-objcopy: {objcopy}')

    hid_late = OUT / 'NativeHidInput.late.o'
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp', nhi_obj, hid_late])

    pkg = DEVICE / 'package'
    motion_obj=OUT/'K70MotionHid.o'
    compile_from_record(cxx_rec,pkg/'K70MotionHid.cpp',motion_obj,
        extra=['-DNATIVE_HID_SOURCE_API=1','-I',include,'-idirafter',sdk_kernel],is_cpp=True)
    motion_bindings,_,_=bind_hid_abi(motion_obj,hid_abi,'__ZTV12K70MotionHid','11IOHIDDevice',
        {'__ZN11IOHIDDevice10gMetaClassE','__ZTV11IOHIDDevice'},'k70-motion-verify',ios_sdk)
    require(all(hid_bindings.get(k)==v for k,v in motion_bindings.items()),'unverified motion HID imports')
    motion_late=OUT/'K70MotionHid.late.o'
    run([objcopy,'--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_K70MotionHid.cpp',motion_obj,motion_late])
    btn_obj = OUT / 'K70HidButtons.o'
    compile_from_record(
        cxx_rec, pkg / 'K70HidButtons.cpp', btn_obj,
        extra=['-DNATIVE_HID_SOURCE_API=1', '-Wno-deprecated-declarations', '-I', include, '-idirafter', sdk_kernel],
        is_cpp=True,
    )
    hid_event_bindings, hid_event_slots, hid_event_bind_objs = bind_hid_abi(
        btn_obj, hid_event_abi, '__ZTV14FuxiHidButtons', '17IOHIDEventService',
        {'__ZN17IOHIDEventService10gMetaClassE', '__ZTV17IOHIDEventService'}, 'hid-event', ios_sdk,
    )
    btn_late = OUT / 'K70HidButtons.late.o'
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_K70HidButtons.cpp', btn_obj, btn_late])

    touch_inc = ['-I', pkg, '-I', geni_spi_dir]
    compile_from_record(cxx_rec, pkg / 'K70HidInputProbe.cpp', OUT / 'K70HidInputProbe.o', extra=['-I', pkg], is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70TouchProbe.cpp', OUT / 'K70TouchProbe.o', extra=touch_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70ButtonProbe.cpp', OUT / 'K70ButtonProbe.o', extra=['-I', pkg], is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70HapticsProbe.cpp', OUT / 'K70HapticsProbe.o', extra=['-I', pkg], is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70Backlight.cpp', OUT / 'K70Backlight.o', extra=['-I', pkg], is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70BacklightProbe.cpp', OUT / 'K70BacklightProbe.o', extra=['-I', pkg], is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_K70Backlight.cpp', OUT / 'K70Backlight.o', OUT / 'K70Backlight.late.o'])

    c_objects = []
    for src in (
        pkg / 'Goodix9916Core.c',
        geni_spi_dir / 'GeniSpi.c',
        pkg / 'QcomRpmh.c',
        pkg / 'QcomMdt.c',
        pkg / 'FatVolume.c',
        pkg / 'QcomSmem.c',
        pkg / 'QcomSmp2p.c',
        pkg / 'QcomQmp.c',
        pkg / 'QcomGlink.c',
        pkg / 'QcomQrtr.c',
        pkg / 'ShengQrtr.c',
        pkg / 'ShengBattmgr.c',
        pkg / 'ShengChargeAuth.c',
        pkg / 'K70Stubs.c',
    ):
        dst = OUT / (src.stem + '.o')
        compile_from_record(c_rec, src, dst, extra=touch_inc, is_cpp=False)
        c_objects.append(dst)

    compile_from_record(bsd_rec, pkg / 'K70AdspFirmware.c', OUT / 'K70AdspFirmware.o', extra=['-I', pkg, '-Wno-error', '-w'], is_cpp=False)
    c_objects.append(OUT / 'K70AdspFirmware.o')

    # M3 ADSP + Battery (PMIC GLINK -> IOPMPowerSource)
    m3_cpp_inc = ['-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare', '-I', pkg]
    compile_from_record(cxx_rec, pkg / 'K70AdspProbe.cpp', OUT / 'K70AdspProbe.o', extra=m3_cpp_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'BatteryProbe.cpp', OUT / 'BatteryProbe.o', extra=m3_cpp_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'ShengBattery.cpp', OUT / 'ShengBattery.o', extra=m3_cpp_inc, is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_ShengBattery.cpp', OUT / 'ShengBattery.o', OUT / 'ShengBattery.late.o'])
    m3_objects = [OUT / 'K70AdspProbe.o', OUT / 'BatteryProbe.o', OUT / 'ShengBattery.late.o']

    # M2 Video: QcomIris SM8550 Iris3 VPU30 decoder + VideoToolbox paravirtualized codec host
    # Built from isolated feed under build/vermeer-v57ap/full-bringup/feeds/QcomIris (never modifies src/*).
    iris = repo_root / 'build/vermeer-v57ap/full-bringup/feeds/QcomIris'
    iris_builder = repo_root / 'src/UniXNU-fuxi/scripts/build-qcom-iris.py'
    require((iris / 'deps/linux/drivers/media/platform/qcom/iris/iris_vpu_buffer.c').is_file(),
            f'missing QcomIris Linux dep in {iris}')
    video_objects = [
        Path(line.split(' ', 1)[1])
        for line in run([sys.executable, iris_builder, iris, OUT / 'qcom-iris', '--tree', ROOT], text=True).splitlines()
        if line.startswith('OBJ ')
    ]
    plat = ROOT / 'kits/Sm8550Platform'
    if not (plat / 'Sm8550VideoCc.c').is_file():
        plat = repo_root / 'build/vermeer-v57ap/full-bringup/feeds/UniXNU-sm8550-common/kits/Sm8550Platform'
    require((plat / 'Sm8550VideoCc.c').is_file() and (plat / 'Sm8550AppsSmmu.c').is_file(),
            f'missing Sm8550VideoCc/Sm8550AppsSmmu in {plat}')
    for stem in ('Sm8550VideoCc', 'Sm8550AppsSmmu'):
        compile_from_record(c_rec, plat / (stem + '.c'), OUT / (stem + '.o'),
                            extra=['-I', plat, '-I', ROOT / 'kits/ArmSmmu4K', '-Os'], is_cpp=False)
        video_objects.append(OUT / (stem + '.o'))
    iris_inc = [
        '-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare',
        '-I', pkg, '-I', iris / 'include', '-I', iris / 'kernel', '-I', iris / 'shim',
        '-I', iris / 'deps/linux/drivers/media/platform/qcom/iris',
        '-I', plat, '-I', ROOT / 'kits/ArmSmmu4K', '-Os',
    ]
    for src in (
        pkg / 'K70VideoProbe.cpp',
        pkg / 'VideoToolboxProbe.cpp',
        iris / 'kernel/IrisMedia.cpp',
        iris / 'kernel/VtHost.cpp',
        iris / 'kernel/VtParavirt.cpp',
    ):
        compile_from_record(cxx_rec, src, OUT / (src.stem + '.o'), extra=iris_inc, is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_VtParavirt.cpp', OUT / 'VtParavirt.o', OUT / 'VtParavirt.late.o'])
    video_objects += [
        OUT / 'K70VideoProbe.o',
        OUT / 'VideoToolboxProbe.o',
        OUT / 'IrisMedia.o',
        OUT / 'VtHost.o',
        OUT / 'VtParavirt.late.o',
    ]

    # M4 Wireless: WCN7850 Wi-Fi (PCIe0 0x1c00000 + Ath12kWifi + WifiNet en0) + Bluetooth (QUP2 SE6 UART14 + QcaBluetooth)
    # Note: WifiFirmware.c and BluetoothFirmware.c are compiled by build-sheng-source-storage.py.
    wifi_dir = repo_root / 'build/vermeer-v57ap/full-bringup/feeds/Ath12kWifi'
    require((wifi_dir / 'include/nw_abi.h').is_file(), f'missing {wifi_dir}/include/nw_abi.h (Ath12kWifi)')
    wifi_inc = ['-I', pkg, '-I', wifi_dir / 'include', '-Wno-error', '-w']
    compile_from_record(cxx_rec, pkg / 'K70WifiProbe.cpp', OUT / 'K70WifiProbe.o', extra=wifi_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'WifiNet.cpp', OUT / 'WifiNet.o', extra=wifi_inc, is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_WifiNet.cpp', OUT / 'WifiNet.o', OUT / 'WifiNet.late.o'])
    wifi_objects = [OUT / 'K70WifiProbe.o', OUT / 'WifiNet.late.o']
    for src in (pkg / 'MhiBoot.c', pkg / 'FuxiWifiGlue.c'):
        compile_from_record(c_rec, src, OUT / (src.stem + '.o'), extra=wifi_inc, is_cpp=False)
        wifi_objects.append(OUT / (src.stem + '.o'))
    wifi_objects += [
        Path(line.split(' ', 1)[1])
        for line in subprocess.check_output(
            [sys.executable, str(DEVICE / 'scripts/build_k70_ath12k_wifi.py'),
             str(wifi_dir), str(OUT / 'ath12k-wifi')],
            timeout=3600, text=True,
        ).splitlines()
        if line.startswith('OBJ ')
    ]

    qbt_dir = repo_root / 'build/vermeer-v57ap/full-bringup/feeds/QcaBluetooth'
    require((qbt_dir / 'include/qbt.h').is_file(), f'missing {qbt_dir}/include/qbt.h (QcaBluetooth)')
    bt_objects = [
        Path(line.split(' ', 1)[1])
        for line in subprocess.check_output(
            [sys.executable, str(DEVICE / 'scripts/build_k70_qca_bluetooth.py'),
             str(qbt_dir), str(OUT / 'qca-bluetooth'), '--tree', str(ROOT)],
            timeout=3600, text=True,
        ).splitlines()
        if line.startswith('OBJ ')
    ]
    bt_inc = ['-I', pkg, '-I', qbt_dir / 'include', '-I', plat, '-I', ROOT / 'kits/ArmSmmu4K', '-Wno-error', '-w']
    compile_from_record(cxx_rec, pkg / 'BluetoothProbe.cpp', OUT / 'BluetoothProbe.o', extra=bt_inc, is_cpp=True)
    bt_objects.append(OUT / 'BluetoothProbe.o')

    # M5 Audio: ADSP AudioReach + dual K70 Awinic AW88261 (0x2113 @ QUP2 SE0 0x34/0x35) + WCD938x mic + ShengAudioService
    audio_objects = []
    audio_c_inc = ['-I', pkg, '-Wno-error', '-w']
    for src in (
        pkg / 'GeniI2c.c',
        pkg / 'ShengGpr.c',
        pkg / 'ShengAudioReach.c',
        pkg / 'FuxiAudioRt.c',
        pkg / 'K70Aw882xx.c',
    ):
        dst = OUT / (src.stem + '.o')
        compile_from_record(c_rec, src, dst, extra=audio_c_inc, is_cpp=False)
        audio_objects.append(dst)
    audio_cpp_inc = ['-I', pkg, '-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare', '-Wno-error', '-w']
    compile_from_record(cxx_rec, pkg / 'K70AudioProbe.cpp', OUT / 'K70AudioProbe.o', extra=audio_cpp_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'ShengAudioService.cpp', OUT / 'ShengAudioService.o', extra=audio_cpp_inc, is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_ShengAudioService.cpp',
         OUT / 'ShengAudioService.o', OUT / 'ShengAudioService.late.o'])
    audio_objects += [OUT / 'K70AudioProbe.o', OUT / 'ShengAudioService.late.o']

    # M6 Camera (WL2868C + CAMCC + CCI0/1/2 + AppleCamera), ADSP SSC SEE QRTR Sensors, Goodix Optical Fingerprint
    m6_inc = ['-I', pkg, '-Wno-pointer-bool-conversion', '-Wno-tautological-pointer-compare', '-Wno-error', '-w']
    compile_from_record(cxx_rec, pkg / 'K70CameraProbe.cpp', OUT / 'K70CameraProbe.o', extra=m6_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70CameraService.cpp', OUT / 'K70CameraService.o', extra=m6_inc, is_cpp=True)
    run([objcopy, '--remove-section=__DATA,__mod_init_func',
         '--globalize-symbol=__GLOBAL__sub_I_K70CameraService.cpp',
         OUT / 'K70CameraService.o', OUT / 'K70CameraService.late.o'])
    compile_from_record(cxx_rec, pkg / 'K70SensorProbe.cpp', OUT / 'K70SensorProbe.o', extra=m6_inc, is_cpp=True)
    compile_from_record(cxx_rec, pkg / 'K70FingerprintProbe.cpp', OUT / 'K70FingerprintProbe.o', extra=m6_inc, is_cpp=True)
    m6_objects = [
        OUT / 'K70CameraProbe.o',
        OUT / 'K70CameraService.late.o',
        OUT / 'K70SensorProbe.o',
        OUT / 'K70FingerprintProbe.o',
    ]

    archive = OUT / 'libK70TouchHid.a'
    archive.unlink(missing_ok=True)
    objects = [
        hid_late,
        motion_late,
        *hid_bind_objs,
        btn_late,
        *hid_event_bind_objs,
        OUT / 'K70HidInputProbe.o',
        OUT / 'K70TouchProbe.o',
        OUT / 'K70ButtonProbe.o',
        OUT / 'K70HapticsProbe.o',
        OUT / 'K70Backlight.late.o',
        OUT / 'K70BacklightProbe.o',
        *c_objects,
        *m3_objects,
        *video_objects,
        *wifi_objects,
        *bt_objects,
        *audio_objects,
        *m6_objects,
    ]
    run(['xcrun', 'ar', 'rcs', archive, *objects])
    (OUT / 'build-report.json').write_text(json.dumps({
        'kernelcache_sha256': hid_abi['kernelcache_sha256'],
        'vtable': hid_abi['vtable'],
        'slots': len(hid_slots),
        'bindings': {n: hex(v) for n, v in sorted(hid_bindings.items())},
        'event_service_vtable': hid_event_abi['vtable'],
        'event_service_slots': len(hid_event_slots),
        'event_service_bindings': {n: hex(v) for n, v in sorted(hid_event_bindings.items())},
        'archive_sha256': sha(archive),
        'objects': [o.name for o in objects],
    }, indent=2) + '\n')
    print(f'PASS Built K70 M1 Goodix9916R + Buttons + Backlight + Haptics + HID archive on V57AP {BUILD}: '
          f'{len(hid_bindings)} IOHIDDevice + {len(hid_event_bindings)} IOHIDEventService bindings, {len(objects)} objects')


if __name__ == '__main__':
    main()
