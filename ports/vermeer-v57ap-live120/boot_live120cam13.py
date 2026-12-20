"""Safely temporary-boot owner-authorized untimed live120cam13 (Camera v11 DemosaicV4 4-core + reopen-safe + UniXNUAppSync) into K70 RAM."""
import os, sys
from pathlib import Path

os.umask(0o077)
D = Path(__file__).resolve().parent
sys.path.insert(0, 'tools')
sys.path.insert(0, str(D))
import k70_round2_trial as t
import temporary as p
from k70_round2_trial import ROOT, BASELINE_PATH, output, load, sha

role = 'live120cam13'
prev_tg = 'camera-20261216-2318-live120cam12'
tg = 'camera-20261216-2318-live120cam13'
assert __debug__
assert (D / 'build-live120cam13.exit').read_text().strip() == 'EXIT:0'
assert '接受 R2 风险' in (D / 'owner-live120-2224.txt').read_text()
pf = load(D / 'live120cam13-proof.json')
spec = load(ROOT / pf['report'])
assert pf['role'] == role and pf['sha256'] == spec['sha256'] == sha(ROOT / spec['file'])
assert sha(ROOT / spec['fat_file']) == spec['fat_sha256']
assert spec['host_verified'] and spec['double_pack_identical'] and not spec['allow_flash'] and spec['unixnu_only_guard']
args = set(spec['kernel_args'].split())
assert {'data-persist=2', 'vsync=120', 'vermeer_usb=0', 'k6usb=2', 'k70_reset_s=0',
        'audio=21', 'sensors=5', 'camera=4', 'csil=1', 'appsync=1', 'wifi=5', 'bluetooth=1',
        'fingerprint=1', 'owner-dataprotect=1'} <= args
assert 'disable-jobs=com.apple.cameracaptured' not in args

def do_boot():
    after_path = output(prev_tg, 'after.json')
    if after_path.exists():
        ref = load(after_path)
    else:
        ref = t.snapshot(75)
        t.verify_against_baseline(ref, load(BASELINE_PATH))
        prev_before = load(output(prev_tg, 'before.json'))
        assert ref['identity']['boot_id_sha256'] != prev_before['identity']['boot_id_sha256']
        t.once(after_path, ref)
    t.verify_against_baseline(ref, load(BASELINE_PATH))
    before = p.boot(tg, role, spec, ref)
    print('LIVE120CAM13_BOOT_ACCEPTED', tg, spec['sha256'], 'before_temp_deci_c', before['battery_temp_deci_c'], flush=True)
    return 0

if __name__ == '__main__':
    sys.exit(t.locked_main(do_boot))
