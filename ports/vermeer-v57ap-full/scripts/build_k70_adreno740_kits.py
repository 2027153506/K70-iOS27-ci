#!/usr/bin/env python3
"""Build K70 (vermeer) Adreno 740 kernel kit, driver objects, and K70 real-device GMU/SQE/ZAP firmware into libAdreno740.a."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd().resolve()
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or Path(__file__).resolve().parents[1]).resolve()
REPO_ROOT = Path(os.environ.get('K70_REPO_ROOT') or '/Volumes/data/dev/K70-iOS27').resolve()
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE

# Redmi K70 (vermeer) real-device GPU firmware pins (from live device / private/android/board-assets)
K70_GMU_BYTES = 66844
K70_GMU_SHA256 = '1a2a419c39046d3141fc5fed5aa7f971de2db40cc7a1d89693c3e26fad64dd98'
K70_SQE_BYTES = 76724
K70_SQE_SHA256 = '96fee336424b139100fc60b5b45a907360e4b3936d7e1d00406b9bd80ca48473'
K70_ZAP_BYTES = 12088
# 本机 HyperOS OS3.0.318.0.WNKCNXM 的 /odm/firmware/a740_zap.mbn：小米正式 OEM 签名的 ELF32 PIL
# (Xiaomi Attestation CA / General Use for Xiaomi Secureboot)，12,088 B；与作者机上 66e9f3d4… 不同。
# 注意 /vendor/firmware/a740_zap.{mdt,b00,b01,b02} 合成品是 QUALCOMM General Use Test Key 0，
# 零售机 TZ 会拒绝验签，禁止使用。
K70_ZAP_SHA256 = 'e657da0d1ac47025caefef1c52e802e51491613476692975008616aaf9e2b4ec'

c_recipe = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json').read_text().strip().rstrip(','))
cxx_recipe = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
out = ROOT / 'build/adreno740'
out.mkdir(parents=True, exist_ok=True)

sources = [ROOT / 'kits/Sm8550Platform' / name for name in ('ShengGmu.c', 'ShengGmuCommandDb.c')]
sources += [ROOT / 'kits/vermeer/ShengGmuVotes.c']
sources += [ROOT / 'kits/AdrenoFirmware' / name for name in
            ('AdrenoHfi.c', 'AdrenoHfiStartup.c', 'AdrenoHfiVotes.c', 'AdrenoFirmware.c')]
sources += sorted(p for p in (ROOT / 'kits/ArmSmmu4K').glob('ArmSmmu4K*.c'))
sources += [ROOT / 'kits/AdrenoPM4/AdrenoPM4.c']

objects = []
driver = ROOT / 'drivers/Adreno740'
staged = out / 'k70-src'
if staged.exists():
    shutil.rmtree(staged)
shutil.copytree(driver, staged, ignore=shutil.ignore_patterns('.git'))
patch_path = REPO_ROOT / 'src/UniXNU-fuxi/patches/adreno740/cpu-table-replay.patch'
if patch_path.is_file():
    res = subprocess.run(['patch', '-f', '-F', '0', '-p1', '--dry-run', '-i', str(patch_path)],
                         cwd=staged, capture_output=True, text=True)
    if res.returncode == 0:
        subprocess.run(['patch', '-f', '-F', '0', '-p1', '-i', str(patch_path)], cwd=staged, check=True)
    else:
        print('Note: cpu-table-replay.patch already present or skipped:', res.stdout.strip()[:120])

trace_hash = hashlib.sha256()
for path in sorted(driver.glob('Native*')):
    if path.is_file():
        trace_hash.update(path.name.encode())
        trace_hash.update((staged / path.name).read_bytes())
trace_id = trace_hash.hexdigest()[:16]
(out / 'gpu-trace-build.json').write_text(json.dumps({
    'source_sha256': trace_hash.hexdigest(),
    'trace_source_id': trace_id,
    'target': TRIPLE,
}, indent=2) + '\n')

# Note: omit NativeAdrenoFirmwareDefaults.cpp (weak stubs) since we embed strong K70 real firmware below!
sources += [staged / path.name for path in sorted(driver.glob('NativeAdreno*.cpp'))
            if path.name not in (
                'NativeAdrenoClient.cpp',
                'NativeAdrenoService.cpp',
                'NativeAdrenoAccelerator.cpp',
                'NativeAdrenoFirmwareDefaults.cpp',
            )]

for source in sources:
    recipe = c_recipe if source.suffix == '.c' else cxx_recipe
    obj = out / (source.stem + ('.kit.o' if source.suffix == '.c' else '.o'))
    command, i = [], 0
    while i < len(recipe['arguments']):
        value = recipe['arguments'][i]
        if value == recipe['file']:
            command.append(str(source))
        elif value == '-o':
            command += ['-o', str(obj)]
            i += 1
        elif value in ('-MF', '-MJ'):
            i += 1
        elif value == '-Xclang' and recipe['arguments'][i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W') and value not in ('-MD', '-MP'):
            command.append(value)
        i += 1
    command += [
        '-I', str(ROOT / 'kits/vermeer'),
        '-I', str(ROOT / 'kits/Sm8550Platform'),
        '-I', str(ROOT / 'kits/AdrenoFirmware'),
        '-I', str(ROOT / 'build/sheng-gmu'),
        '-I', str(ROOT / 'build/sheng-gpu-smmu'),
        '-I', str(ROOT / 'kits/AdrenoPM4'),
        '-I', str(ROOT / 'kits/ArmSmmu4K'),
        '-I', str(ROOT / '.cache/xnu-work/osfmk'),
        '-DNATIVE_GPU_BUILD_ID=0x' + trace_id + 'ULL',
        '-I', str(staged),
        '-I', str(ROOT / 'build/adreno740/include'),
        '-Wall', '-Wextra', '-Werror',
        '-Wno-unused-parameter', '-Wno-incompatible-sysroot', '-Wno-c99-designator',
        '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
        '-Wno-unnecessary-virtual-specifier',
    ]
    result = subprocess.run(command, cwd=recipe['directory'], capture_output=True, text=True)
    if result.returncode:
        sys.exit(str(source) + ':\n' + result.stderr[-2500:])
    objects.append(obj)

fw_dir = REPO_ROOT / 'build/vermeer-v57ap/full-bringup/fw/gpu'
embedded = [
    ('_native_adreno_firmware_image', fw_dir / 'gmu_gen70200.bin', K70_GMU_BYTES, K70_GMU_SHA256, 'vermeer/gmu_gen70200.bin'),
    ('_native_adreno_sqe_firmware_image', fw_dir / 'a740_sqe.fw', K70_SQE_BYTES, K70_SQE_SHA256, 'vermeer/a740_sqe.fw'),
    ('_native_adreno_zap_image', fw_dir / 'a740_zap.mbn', K70_ZAP_BYTES, K70_ZAP_SHA256, 'vermeer/a740_zap.mbn'),
]
assembly = ['.section __DATA_CONST,__const']
for label, path, expected_bytes, expected_sha, desc in embedded:
    blob = path.read_bytes() if path.is_file() else b''
    actual_sha = hashlib.sha256(blob).hexdigest() if blob else '<missing>'
    if len(blob) != expected_bytes or actual_sha != expected_sha:
        sys.exit(f'K70 GPU firmware {desc} at {path} mismatch: got {len(blob)} B sha256={actual_sha}, want {expected_bytes} B sha256={expected_sha}')
    assembly += [
        '.p2align 12', '.globl ' + label, label + ':', '.incbin ' + json.dumps(str(path)), label + '_end:',
        '.p2align 3', '.globl ' + label + '_size', label + '_size:', '.quad ' + label + '_end-' + label,
    ]
(out / 'firmware.S').write_text('\n'.join(assembly) + '\n')
subprocess.run(['xcrun', 'clang', '-target', TRIPLE, '-Wno-incompatible-sysroot', '-c', out / 'firmware.S',
                '-o', out / 'firmware.o'], check=True)
objects.append(out / 'firmware.o')

archive = out / 'libAdreno740.a'
subprocess.run(['xcrun', 'ar', 'rcs', archive, *objects], check=True)
defined = subprocess.run(['xcrun', 'nm', '-g', archive], capture_output=True, text=True).stdout
missing = [s for s in (
    '_ShengGmuColdStart', '_ShengGmuBuildStartup',
    '_ShengGmuCommandDbInputs', '_AdrenoFirmwarePlanGmu',
    '_ArmSmmu4KAttachStreams', '_ArmSmmu4KBindMmio', '_AdrenoPM4Type7',
    '_NativeAdrenoGmuContextBringup',
) if (' T ' + s) not in defined and (' S ' + s) not in defined]
if missing:
    sys.exit('Required kit definitions absent: ' + ', '.join(missing))
print('PASS: %d K70 Adreno 740 kit objects archived (with K70 GMU + SQE + TZ-signed ZAP) and all required symbols present'
      % len(objects))
