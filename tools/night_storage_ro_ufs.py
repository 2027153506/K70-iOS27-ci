"""Generate and host-verify K70 Read-Only ShengUfs Probe Patch + 256 GB Storage Plan.

Purely offline (zero device I/O, never modifies src/ or sealed manifests).
Outputs:
  - ports/vermeer-v57ap-night/shengufs-readonly-probe.patch
  - reports/night-storage-plan.json
"""
import difflib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from bridge import PRIVATE, REPORT, now, save
from diagnostic_kernel import replace_once
from validate import ROOT, digest, require
from vermeer_map import LAB, atomic, load, sha

UFS_SRC = ROOT / 'src/UniXNU-vermeer/drivers/ShengUfs'
PATCH_OUT = ROOT / 'ports/vermeer-v57ap-night/shengufs-readonly-probe.patch'
PLAN_OUT = REPORT / 'night-storage-plan.json'
GPT_DIR = PRIVATE / 'recovery-gpt-20261215'

RO_CHECK_HELPER = """
// K70_UFS_READONLY_PROBE: hard choke-point allowlist enforcing ZERO medium writes.
static inline bool k70RoCommandAllowed (const uint8_t *ucd, uint32_t direction)
{
  if (direction != 0U && direction != 2U) return false;
  const uint8_t type = ucd[0];
  if (type == 0x00) return direction == 0U;   // NOP OUT
  if (type == 0x16) {
    // QUERY REQUEST: Standard Read (0x01) of READ_ATTRIBUTE (0x03) or READ_FLAG (0x05) only.
    return direction == 0U && ucd[5] == 0x01 && (ucd[12] == 0x03 || ucd[12] == 0x05);
  }
  if (type == 0x01) {
    if (ucd[1] & 0x20) return false;          // Reject W (host->device write) bit unconditionally.
    const uint8_t op = ucd[16];
    if (op == 0x00 || op == 0x12 || op == 0x25 || op == 0x28 || op == 0xa0) return true;
    // Allow START STOP UNIT (0x1b) ONLY for W-LUN 0xd0 ACTIVE power wake (cdb[4]==0x10), no data.
    if (op == 0x1b && ucd[2] == 0xd0 && ucd[20] == 0x10 && direction == 0U) return true;
    return false;
  }
  return false;
}
"""


def build_readonly_patch():
    """Produce unified diff turning ShengUfs into a 100% write-impossible read-only probe."""
    rc_orig = (UFS_SRC / 'RootCommands.h').read_text()
    rc = rc_orig
    rc = replace_once(
        rc,
        'static IOReturn hostIssue (const UfsSlot &slot, uint32_t direction, uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline,\n'
        '                           uint32_t *ocs, const UfsPrd *prd = nullptr, unsigned prds = 0, const void *buffer = nullptr)\n{\n',
        RO_CHECK_HELPER
        + '\nstatic IOReturn hostIssue (const UfsSlot &slot, uint32_t direction, uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline,\n'
          '                           uint32_t *ocs, const UfsPrd *prd = nullptr, unsigned prds = 0, const void *buffer = nullptr)\n{\n'
          '  if (!k70RoCommandAllowed (slot.ucd, direction)) { *ocs = 15; return kIOReturnNotWritable; }\n',
    )
    rc = replace_once(
        rc,
        'static IOReturn hostScsiIssue (const UfsSlot &slot, uint8_t lun, const uint8_t *cdb, unsigned cdbLength, unsigned direction,\n'
        '                               uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline, uint32_t *scsiStatus,\n'
        '                               const UfsPrd *prd = nullptr, unsigned prds = 0, const void *buffer = nullptr)\n{\n',
        'static IOReturn hostScsiIssue (const UfsSlot &slot, uint8_t lun, const uint8_t *cdb, unsigned cdbLength, unsigned direction,\n'
        '                               uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline, uint32_t *scsiStatus,\n'
        '                               const UfsPrd *prd = nullptr, unsigned prds = 0, const void *buffer = nullptr)\n{\n'
        '  if (direction == 1U) { *scsiStatus = 0xffff; return kIOReturnNotWritable; }\n',
    )
    for fn, ret in [
        ('hostLogOpen', 'false'),
        ('hostStoreOpen', 'false'),
        ('hostWrite4k', 'kIOReturnNotWritable'),
        ('hostSyncCache', 'kIOReturnNotWritable'),
    ]:
        matches = re.findall(r'(?m)^static (?:bool|IOReturn) ' + fn + r' \([^\n]*\)\n\{\n', rc)
        require(len(matches) == 1, 'missing fn in RootCommands.h: ' + fn)
        rc = replace_once(rc, matches[0], matches[0] + f'  return {ret}; // K70_UFS_READONLY_PROBE: hard-disabled\n')

    nu_orig = (UFS_SRC / 'NativeUfs.cpp').read_text()
    nu = nu_orig
    nu = replace_once(
        nu,
        'const char *gRootPartitionName = "userdata";',
        'const char *gRootPartitionName = "unixnu";',
    )
    nu = replace_once(
        nu,
        'static unsigned storeMode (void)\n{\n',
        'static unsigned storeMode (void)\n{\n  return 0; // K70_UFS_READONLY_PROBE\n',
    )
    nu = replace_once(
        nu,
        'static unsigned logMode (void)\n{\n',
        'static unsigned logMode (void)\n{\n  return 0; // K70_UFS_READONLY_PROBE\n',
    )
    nu = replace_once(
        nu,
        'static int storeWrite (uint64_t rel, uint32_t blocks, const void *src, bool fua)\n{\n',
        'static int storeWrite (uint64_t rel, uint32_t blocks, const void *src, bool fua)\n{\n'
        '  (void)rel; (void)blocks; (void)src; (void)fua; return 0; // K70_UFS_READONLY_PROBE\n',
    )
    nu = replace_once(
        nu,
        '  if (PE_parse_boot_argn ("wifi", &wifi, sizeof (wifi)) && wifi >= 2) {',
        '  if (false && PE_parse_boot_argn ("wifi", &wifi, sizeof (wifi)) && wifi >= 2) { // K70_UFS_READONLY_PROBE',
    )
    nu = replace_once(
        nu,
        '  if (dpu >= 2 || scanout) {',
        '  if (false && (dpu >= 2 || scanout)) { // K70_UFS_READONLY_PROBE',
    )

    diff = ''.join(difflib.unified_diff(rc_orig.splitlines(True), rc.splitlines(True),
                                        'a/RootCommands.h', 'b/RootCommands.h'))
    diff += ''.join(difflib.unified_diff(nu_orig.splitlines(True), nu.splitlines(True),
                                         'a/NativeUfs.cpp', 'b/NativeUfs.cpp'))
    atomic(PATCH_OUT, diff.encode())
    return diff


def test_ro_chokepoint():
    """Compile and run ASan+UBSan host unit test against k70RoCommandAllowed."""
    harness = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
{RO_CHECK_HELPER}
int main(void) {{
    uint8_t ucd[32];
    // Allowed: NOP OUT (dir 0)
    memset(ucd, 0, sizeof(ucd));
    assert(k70RoCommandAllowed(ucd, 0));
    assert(!k70RoCommandAllowed(ucd, 1));
    assert(!k70RoCommandAllowed(ucd, 2));

    // Allowed: QUERY Standard Read ATTR (0x03) and FLAG (0x05)
    memset(ucd, 0, sizeof(ucd));
    ucd[0] = 0x16; ucd[5] = 0x01; ucd[12] = 0x03;
    assert(k70RoCommandAllowed(ucd, 0));
    ucd[12] = 0x05;
    assert(k70RoCommandAllowed(ucd, 0));
    // Rejected: QUERY WRITE_ATTR (0x04), SET_FLAG (0x06), CLEAR_FLAG (0x07), WRITE_DESC (0x02), Standard Write (0x81)
    for (uint8_t bad_op = 0; bad_op < 16; bad_op++) {{
        if (bad_op == 0x03 || bad_op == 0x05) continue;
        ucd[5] = 0x01; ucd[12] = bad_op;
        assert(!k70RoCommandAllowed(ucd, 0));
    }}
    ucd[5] = 0x81; ucd[12] = 0x03;
    assert(!k70RoCommandAllowed(ucd, 0));

    // Allowed read-only SCSI opcodes: TUR(0x00), INQUIRY(0x12), READ_CAP10(0x25), READ10(0x28), REPORT_LUNS(0xa0)
    uint8_t good_scsi[] = {{ 0x00, 0x12, 0x25, 0x28, 0xa0 }};
    for (unsigned i = 0; i < sizeof(good_scsi); i++) {{
        memset(ucd, 0, sizeof(ucd));
        ucd[0] = 0x01; ucd[1] = 0x40; ucd[16] = good_scsi[i];
        assert(k70RoCommandAllowed(ucd, 2));
        // Must NEVER pass with direction=1 or W-bit (0x20)
        assert(!k70RoCommandAllowed(ucd, 1));
        ucd[1] = 0x20;
        assert(!k70RoCommandAllowed(ucd, 2));
    }}

    // Allowed SSU (0x1b) ONLY to W-LUN 0xd0 ACTIVE (0x10) with dir 0
    memset(ucd, 0, sizeof(ucd));
    ucd[0] = 0x01; ucd[2] = 0xd0; ucd[16] = 0x1b; ucd[20] = 0x10;
    assert(k70RoCommandAllowed(ucd, 0));
    ucd[2] = 0x00; // LUN 0 rejected
    assert(!k70RoCommandAllowed(ucd, 0));
    ucd[2] = 0xd0; ucd[20] = 0x30; // PowerDown rejected
    assert(!k70RoCommandAllowed(ucd, 0));

    // Exhaustively verify EVERY OTHER SCSI opcode (including WRITE6 0x0a, WRITE10 0x2a, SYNC_CACHE 0x35,
    // FORMAT 0x04, UNMAP 0x42, WRITE_SAME 0x41/0x93, WRITE16 0x8a, SECURITY_OUT 0xb5) is REJECTED!
    unsigned rejected = 0;
    for (unsigned op = 0; op < 256; op++) {{
        if (op == 0x00 || op == 0x12 || op == 0x1b || op == 0x25 || op == 0x28 || op == 0xa0) continue;
        memset(ucd, 0, sizeof(ucd));
        ucd[0] = 0x01; ucd[1] = 0x40; ucd[16] = (uint8_t)op;
        assert(!k70RoCommandAllowed(ucd, 0));
        assert(!k70RoCommandAllowed(ucd, 1));
        assert(!k70RoCommandAllowed(ucd, 2));
        rejected++;
    }}
    printf("PASS k70RoCommandAllowed: all 250 non-read SCSI opcodes + all query writes + all dir=1/W-bit rejected (rejected=%u)\\n", rejected);
    return 0;
}}
"""
    with tempfile.TemporaryDirectory(dir=LAB / 'night-sprint') as d:
        src = Path(d) / 'test_ro.c'
        exe = Path(d) / 'test_ro'
        src.write_text(harness)
        from vermeer_input import CLT
        subprocess.run([CLT + '/usr/bin/clang', '-isysroot', CLT + '/SDKs/MacOSX.sdk',
                        '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        src, '-o', exe], check=True)
        out = subprocess.check_output([exe], text=True, timeout=15).strip()
        print(out, flush=True)
        return out


def compute_gpt_plans():
    """Compute exact 1 MiB-aligned sda30 unixnu partition plans from THIS K70's real sda GPT."""
    hdr = (GPT_DIR / 'sda-main.header').read_bytes()
    ents = (GPT_DIR / 'sda-main.entries').read_bytes()
    sig, _, _, _, _, cur, bak, first_u, last_u = struct.unpack_from('<8sIIIIQQQQ', hdr, 0)
    require(sig == b'EFI PART', 'bad sda GPT')
    num_ent, ent_sz = struct.unpack_from('<II', hdr, 80)
    used = 0
    userdata = None
    for i in range(num_ent):
        e = ents[i * ent_sz:(i + 1) * ent_sz]
        if not any(e[:16]):
            continue
        used += 1
        flba, llba = struct.unpack_from('<QQ', e, 32)
        name = e[56:128].decode('utf-16le').rstrip('\0')
        if name == 'userdata':
            userdata = dict(slot=f'sda{i+1}', first_lba=flba, last_lba=llba,
                            blocks=llba - flba + 1, bytes=(llba - flba + 1) * 4096)
    require(userdata is not None and used == 29 and num_ent == 32, 'unexpected sda GPT layout')

    # Root image size from verified migration_stage: 16,633,561,088 B = 4,060,928 4K blocks (~15.49 GiB)
    root_bytes = 16633561088
    root_blocks = (root_bytes + 4095) // 4096
    plans = {}
    for gib in (32, 48, 64):
        unixnu_blocks_target = gib * (1 << 30) // 4096
        # Align unixnu first_lba to 1 MiB (256 4K blocks)
        unixnu_first = ((userdata['last_lba'] + 1 - unixnu_blocks_target) // 256) * 256
        unixnu_last = userdata['last_lba']
        unixnu_blocks = unixnu_last - unixnu_first + 1
        ud_first = userdata['first_lba']
        ud_last = unixnu_first - 1
        ud_blocks = ud_last - ud_first + 1
        require(ud_first < ud_last and ud_last + 1 == unixnu_first and unixnu_last == last_u, 'LBA math')
        require(unixnu_blocks > root_blocks + 256 * 1024, 'unixnu too small for root + 1 GiB log')
        plans[f'unixnu_{gib}GiB'] = dict(
            userdata_sda29=dict(first_lba=ud_first, last_lba=ud_last, blocks=ud_blocks,
                                gib=round(ud_blocks * 4096 / (1 << 30), 2)),
            unixnu_sda30=dict(first_lba=unixnu_first, last_lba=unixnu_last, blocks=unixnu_blocks,
                              gib=round(unixnu_blocks * 4096 / (1 << 30), 2),
                              root_gib=round(root_bytes / (1 << 30), 2),
                              persistent_data_plus_log_gib=round((unixnu_blocks - root_blocks) * 4096 / (1 << 30), 2)),
        )
    return dict(
        lun='sda',
        lba_bytes=4096,
        total_gpt_slots=num_ent,
        used_gpt_slots=used,
        free_gpt_slots=num_ent - used,
        first_usable_lba=first_u,
        last_usable_lba=last_u,
        current_userdata_sda29=userdata,
        ios_root_image_bytes=root_bytes,
        ios_root_image_blocks=root_blocks,
        carve_options=plans,
    )


def main():
    os.umask(0o077)
    diff = build_readonly_patch()
    test_out = test_ro_chokepoint()
    gpt_plans = compute_gpt_plans()
    report = dict(
        generated_at=now(),
        device='Redmi K70 (vermeer / 23113RKC6C / 256 GB UFS 4.0)',
        options_comparison=dict(
            option_1_ram_root=dict(
                feasible=False,
                reason='iOS 27 OS+SystemOS nonzero pages = 15.38 GB (~14.33 GiB), exceeds 256 MiB sparse limit, 768 MiB fastboot limit, and 6 GiB ADT RAM window.',
            ),
            option_2_usb_host_root=dict(
                feasible='DEFERRED',
                reason='Adding IOUSBMassStorageDriver + IOUSBHostFamily pulls AppleSMC & IOSerialFamily (5 missing, 98 stubbed; fails prelink policy) and requires host-mode USB OTG VBUS/PHY bring-up.',
            ),
            option_3_readonly_ufs_probe=dict(
                feasible=True,
                recommended_first_daytime_step=True,
                reason='Zero risk to HyperOS/userdata: hard-blocks direction=1, W-bit, and all 250 non-read SCSI opcodes inside hostIssue(), verifying SM8550 UFS controller + SMMU SID 0x60 + LUN0 GPT readback before any partitioning.',
                patch_file=str(PATCH_OUT.relative_to(ROOT)),
                patch_sha256=sha(PATCH_OUT),
                host_asan_ubsan_test=test_out,
            ),
            option_4_dualboot_sda30_unixnu=dict(
                feasible=True,
                requires_daytime_backup_and_userdata_reformat=True,
                preserves_hyperos_slot_b=True,
                reason='sda has 3 spare GPT slots (29/32 used). Carving sda30 unixnu (32/48/64 GiB) from tail of sda29 userdata after backing up personal data enables full native iOS 27.0.1 APFS root + persistent Data alongside HyperOS B slot.',
            ),
        ),
        real_k70_sda_gpt=gpt_plans,
        device_modified=False,
    )
    save(PLAN_OUT, report)
    print(f'PASS storage plan + read-only ShengUfs patch written to {PLAN_OUT.relative_to(ROOT)}', flush=True)


if __name__ == '__main__':
    main()
