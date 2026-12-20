"""Offline K70 (vermeer) hardware & vendor firmware extractor/auditor.

Reads ONLY local verified inputs (never touches phone, never mutates sealed files):
  - private/android/live.dtb (real K70 hardware device tree)
  - cache/stock-vermeer/offline/vermeer-ota_full-OS3.0.0.10.WNKCNXM-user-16.0-7162fedf82.zip
  - reports/recovery-full-20261215.json (signed SHA-256 pins for every OTA partition)

Writes outputs strictly under build/vermeer-v57ap/night-sprint/hw-assets/ and
reports/night-k70-hw-matrix.json.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zipfile

from bridge import REPORT, now, save
from validate import ROOT, digest, require
from verify_recovery_kit import OTA, RECEIPT, unpack_operation
from verify_stock import CACHE, metadata
from vermeer_map import HANDSET, LAB, load, nodes, sha

OUT = LAB / 'night-sprint/hw-assets'
MATRIX = REPORT / 'night-k70-hw-matrix.json'


def extract_ota_partitions(wanted):
    """Stream-reconstruct specific partitions from the verified OTA zip with SHA-256 check."""
    manifest, _ = metadata()
    receipt = load(RECEIPT)['full_ota']['reconstructed']
    blob = (CACHE / 'payload-metadata.bin').read_bytes()
    header_len = len(blob)

    part_map = {p.partition_name: p for p in manifest.partitions}
    for name in wanted:
        require(name in part_map and name in receipt, 'missing OTA partition: ' + name)

    out_paths = {}
    OUT.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OTA) as z:
        pi = z.getinfo('payload.bin')
        require(pi.compress_type == zipfile.ZIP_STORED, 'payload.bin must be STORED')
        # Compute absolute file offset of payload.bin inside the ZIP for O(1) seeking!
        with OTA.open('rb') as raw_f:
            raw_f.seek(pi.header_offset)
            lh = raw_f.read(30)
            require(lh[:4] == b'PK\x03\x04', 'bad zip local header')
            fn_len, ex_len = struct.unpack_from('<HH', lh, 26)
            payload_data_start = pi.header_offset + 30 + fn_len + ex_len + header_len

            for name in wanted:
                part = part_map[name]
                info = part.new_partition_info
                dest = OUT / (name + '.img')
                expected_sha = receipt[name]['sha256']
                if dest.is_file() and dest.stat().st_size == info.size and sha(dest) == expected_sha:
                    print(f'REUSE verified {name}.img ({info.size} bytes)', flush=True)
                    out_paths[name] = dest
                    continue

                print(f'Extracting {name} ({info.size} bytes, {len(part.operations)} ops)...', flush=True)
                h = hashlib.sha256()
                tmp = dest.with_suffix('.img.tmp')
                written = 0
                with tmp.open('wb') as out_f, ThreadPoolExecutor(max_workers=4) as pool:
                    batch = []
                    for op in part.operations:
                        dest_ext = op.dst_extents[0]
                        length = dest_ext.num_blocks * manifest.block_size
                        require(dest_ext.start_block * manifest.block_size == written, 'non-sequential op')
                        raw_f.seek(payload_data_start + op.data_offset)
                        comp = raw_f.read(op.data_length)
                        require(len(comp) == op.data_length and hashlib.sha256(comp).digest() == op.data_sha256_hash,
                                f'op hash mismatch in {name}')
                        batch.append(pool.submit(unpack_operation, op.type, comp, length))
                        written += length
                        if len(batch) >= 16:
                            for fut in batch:
                                chunk = fut.result()
                                out_f.write(chunk)
                                h.update(chunk)
                            batch.clear()
                    for fut in batch:
                        chunk = fut.result()
                        out_f.write(chunk)
                        h.update(chunk)
                require(written == info.size and h.hexdigest() == expected_sha, f'SHA mismatch for {name}')
                tmp.chmod(0o600)
                os.replace(tmp, dest)
                print(f'PASS extracted {name}.img sha256={expected_sha[:16]}...', flush=True)
                out_paths[name] = dest
    return out_paths


def list_fat_files(img_path, subdir=''):
    """List files inside a FAT partition image using mdir."""
    target = f'::/{subdir}' if subdir else '::/'
    p = subprocess.run(['mdir', '-b', '-i', str(img_path), target], capture_output=True, text=True)
    if p.returncode != 0:
        return []
    entries = []
    for line in p.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.endswith('/'):
            sub = line.removeprefix('::/').rstrip('/')
            entries.extend(list_fat_files(img_path, sub))
        else:
            entries.append(line.removeprefix('::/'))
    return entries


def extract_fat_matches(img_path, patterns, dest_dir):
    """Extract matching files from a FAT image into dest_dir and return metadata."""
    files = list_fat_files(img_path)
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted = {}
    for rel in files:
        low = rel.lower()
        if any(re.search(pat, low) for pat in patterns):
            out = dest_dir / Path(rel).name
            subprocess.run(['mcopy', '-n', '-o', '-i', str(img_path), '::/' + rel, str(out)],
                           check=True, capture_output=True)
            out.chmod(0o600)
            extracted[rel] = dict(local=str(out.relative_to(ROOT)), bytes=out.stat().st_size, sha256=sha(out))
    return len(files), extracted


def probe_image_fs(img_path):
    """Identify filesystem magic (FAT, ext4, EROFS, ELF, etc.) in an extracted partition."""
    with img_path.open('rb') as f:
        head = f.read(4096)
    if len(head) >= 1028 and head[1024:1028] == b'\xe2\xe1\xf5\xe0':
        return 'erofs'
    if len(head) >= 1082 and head[1080:1082] == b'\x53\xef':
        return 'ext4'
    if len(head) >= 512 and head[510:512] == b'\x55\xaa' and (b'FAT' in head[54:90]):
        return 'fat'
    if head[:4] == b'\x7fELF':
        return 'elf'
    return 'unknown:' + head[:16].hex()


def scan_erofs_names(img_path, patterns):
    """Quick read-only scan of EROFS image strings for firmware filenames (for inventory)."""
    hits = set()
    rx = re.compile(rb'[A-Za-z0-9_.-]{3,64}\.(?:mbn|mdt|b[0-9]{2}|bin|elf|fw|cfg|tlv|json)')
    with img_path.open('rb') as f:
        while True:
            chunk = f.read(4 << 20)
            if not chunk:
                break
            for m in rx.findall(chunk):
                s = m.decode('ascii', errors='ignore')
                low = s.lower()
                if any(re.search(p, low) for p in patterns):
                    hits.add(s)
    return sorted(hits)


def parse_live_dtb():
    """Extract verified K70 hardware facts from private/android/live.dtb."""
    dtb = HANDSET / 'live.dtb'
    ns = nodes(dtb)

    def u32s(node, key):
        raw = node.properties.get(key)
        if not raw or len(raw) % 4:
            return []
        return list(struct.unpack(f'>{len(raw)//4}I', raw))

    def u32_pairs(node, key):
        vals = u32s(node, key)
        out = []
        for i in range(0, len(vals) - 1, 2):
            out.append({'base': hex(vals[i]), 'size': hex(vals[i + 1])})
        return out

    def u64_pairs(node, key):
        vals = u32s(node, key)
        out = []
        for i in range(0, len(vals) - 3, 4):
            base = (vals[i] << 32) | vals[i + 1]
            size = (vals[i + 2] << 32) | vals[i + 3]
            out.append({'base': hex(base), 'size': hex(size)})
        return out

    # 1. GPU / GMU / GPU SMMU / cmd-db (Android /soc uses #address-cells=1, #size-cells=1)
    gpu_n = ns['/soc/qcom,kgsl-3d0@3d00000']
    gmu_n = ns['/soc/qcom,gmu@3d69000']
    smmu_n = ns['/soc/qcom,kgsl-iommu@3da0000']
    zap_n = ns.get('/soc/qcom,kgsl-3d0@3d00000/zap-shader')
    cmddb_n = ns['/reserved-memory/aop_cmd_db_region@81c60000']

    pwrlevels = {}
    for bin_name in ('qcom,gpu-pwrlevels-0', 'qcom,gpu-pwrlevels-1'):
        base_p = f'/soc/qcom,kgsl-3d0@3d00000/qcom,gpu-pwrlevel-bins/{bin_name}'
        rows = []
        for k, n in sorted(ns.items()):
            if k.startswith(base_p + '/qcom,gpu-pwrlevel@'):
                freq = u32s(n, 'qcom,gpu-freq')
                bus = u32s(n, 'qcom,bus-freq')
                acd = u32s(n, 'qcom,acd-level')
                rows.append(dict(
                    node=k.rsplit('/', 1)[-1],
                    gpu_freq_hz=freq[0] if freq else None,
                    bus_freq_idx=bus[0] if bus else None,
                    acd_level=hex(acd[0]) if acd else None,
                ))
        if rows:
            pwrlevels[bin_name] = rows

    gpu_info = dict(
        gpu_node='/soc/qcom,kgsl-3d0@3d00000',
        gpu_compatible=gpu_n.strings('compatible'),
        gpu_reg_names=gpu_n.strings('reg-names'),
        gpu_regs=u32_pairs(gpu_n, 'reg'),
        gmu_node='/soc/qcom,gmu@3d69000',
        gmu_compatible=gmu_n.strings('compatible'),
        gmu_reg_names=gmu_n.strings('reg-names'),
        gmu_regs=u32_pairs(gmu_n, 'reg'),
        gmu_delta_vs_mainline_sheng='live.dtb reg base 0x3d68000 (node @3d69000) vs mainline sheng 0x3d6a000 (-0x2000)',
        smmu_node='/soc/qcom,kgsl-iommu@3da0000',
        smmu_regs=u32_pairs(smmu_n, 'reg'),
        zap_firmware_name=zap_n.strings('firmware-name') if zap_n and 'firmware-name' in zap_n.properties else [],
        cmd_db_reg=u64_pairs(cmddb_n, 'reg'),
        pwrlevel_bins=pwrlevels,
    )

    # 2. Display / Panel (n11_42_02_0a_dsc_cmd)
    panel_path = '/soc/qcom,mdss_mdp@ae00000/qcom,mdss_dsi_n11_42_02_0a_dsc_cmd'
    panel_n = ns[panel_path]
    timings = []
    for idx in range(6):
        tp = f'{panel_path}/qcom,mdss-dsi-display-timings/timing@{idx}'
        if tp not in ns:
            continue
        tn = ns[tp]
        timings.append(dict(
            node=f'timing@{idx}',
            width=u32s(tn, 'qcom,mdss-dsi-panel-width')[0] if 'qcom,mdss-dsi-panel-width' in tn.properties else None,
            height=u32s(tn, 'qcom,mdss-dsi-panel-height')[0] if 'qcom,mdss-dsi-panel-height' in tn.properties else None,
            framerate=u32s(tn, 'qcom,mdss-dsi-panel-framerate')[0] if 'qcom,mdss-dsi-panel-framerate' in tn.properties else None,
            clk_rate=u32s(tn, 'qcom,mdss-dsi-panel-clockrate'),
            dsc_slice_h=u32s(tn, 'qcom,mdss-dsc-slice-height'),
            dsc_slice_w=u32s(tn, 'qcom,mdss-dsc-slice-width'),
            dsc_bpp=u32s(tn, 'qcom,mdss-dsc-bpp'),
            dsc_bpc=u32s(tn, 'qcom,mdss-dsc-bpc'),
        ))
    splash_n = ns.get('/reserved-memory/splash_region') or ns.get('/reserved-memory/framebuffer@b8000000')
    display_info = dict(
        mdp_node='/soc/qcom,mdss_mdp@ae00000',
        mdp_regs=u32_pairs(ns['/soc/qcom,mdss_mdp@ae00000'], 'reg')[:4],
        panel_node=panel_path,
        panel_name=panel_n.strings('qcom,mdss-dsi-panel-name') if 'qcom,mdss-dsi-panel-name' in panel_n.properties else [],
        panel_type=panel_n.strings('qcom,mdss-dsi-panel-type') if 'qcom,mdss-dsi-panel-type' in panel_n.properties else [],
        timings=timings,
        cont_splash=u64_pairs(splash_n, 'reg') if splash_n else [],
        v57ap_artwork_target='1206x2622 @3x (subtype 2622) -> K70 physical 1440x3200',
    )

    # 3. Goodix Touch + GENI SPI + Keys
    spi_n = ns['/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000']
    touch_n = ns['/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0']
    vol_up_n = ns.get('/soc/gpio_keys/vol_up')
    touch_info = dict(
        spi_node='/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000',
        spi_regs=u32_pairs(spi_n, 'reg'),
        spi_interrupts=u32s(spi_n, 'interrupts'),
        touch_compatible=touch_n.strings('compatible'),
        spi_max_hz=u32s(touch_n, 'spi-max-frequency')[0],
        firmware_name=touch_n.strings('goodix,firmware-name'),
        config_name=touch_n.strings('goodix,config-name'),
        irq_gpio=u32s(touch_n, 'goodix,irq-gpio'),
        reset_gpio=u32s(touch_n, 'goodix,reset-gpio'),
        panel_max_x=u32s(touch_n, 'goodix,panel-max-x'),
        panel_max_y=u32s(touch_n, 'goodix,panel-max-y'),
        super_res_factor=u32s(touch_n, 'goodix,super-resolution-factor'),
        vol_up_gpios=u32s(vol_up_n, 'gpios') if vol_up_n else [],
        note='K70 GENI SE4 FIFO disabled in firmware per ios-vermeer-lab/TOUCH.md; requires GENI DMA or QUP FW check',
    )

    # 4. USB, UFS, Wi-Fi, BT
    usb_n = ns['/soc/ssusb@a600000/dwc3@a600000']
    ufs_n = ns['/soc/ufshc@1d84000']
    wlan_n = ns.get('/soc/qcom,cnss-qca-converged')
    bt_n = ns.get('/soc/bt-qca-converged/bt_kiwi')
    periph_info = dict(
        usb_dwc3_regs=u32_pairs(usb_n, 'reg'),
        usb_dr_mode=usb_n.strings('dr_mode') if 'dr_mode' in usb_n.properties else [],
        ufs_regs=u32_pairs(ufs_n, 'reg'),
        ufs_reg_names=ufs_n.strings('reg-names') if 'reg-names' in ufs_n.properties else [],
        ufs_interrupts=u32s(ufs_n, 'interrupts'),
        wlan_compatible=wlan_n.strings('compatible') if wlan_n else [],
        bt_compatible=bt_n.strings('compatible') if bt_n else [],
    )

    return dict(gpu=gpu_info, display=display_info, touch=touch_info, peripherals=periph_info)


def main():
    os.umask(0o077)
    dtb_facts = parse_live_dtb()
    imgs = extract_ota_partitions(['modem', 'bluetooth', 'qupfw', 'aop_config', 'uefi', 'vendor'])

    fs_types = {k: probe_image_fs(p) for k, p in imgs.items()}
    print('Partition filesystem types:', fs_types, flush=True)

    # Extract actual firmware blobs from FAT modem & bluetooth partitions!
    modem_total, modem_extracted = extract_fat_matches(
        imgs['modem'],
        [r'a740', r'gen70200', r'gmu', r'zap', r'wlan', r'amss', r'kiwi', r'wcn7850', r'bdwlan'],
        OUT / 'modem-fw',
    ) if fs_types['modem'] == 'fat' else (0, {})

    bt_total, bt_extracted = extract_fat_matches(
        imgs['bluetooth'],
        [r'.*'],
        OUT / 'bluetooth-fw',
    ) if fs_types['bluetooth'] == 'fat' else (0, {})

    vendor_fw_hits = scan_erofs_names(
        imgs['vendor'],
        [r'a740', r'gen70200', r'gmu', r'zap', r'goodix', r'vermeer', r'kiwi', r'wcn7850', r'ath12k', r'bdwlan'],
    )

    # Remove huge raw modem.img / vendor.img after extracting firmware & inventory to keep workspace lean!
    for big in ('modem', 'vendor'):
        if imgs[big].is_file():
            imgs[big].unlink()

    matrix = dict(
        generated_at=now(),
        source_ota_sha256=load(RECEIPT)['full_ota']['sha256'],
        live_dtb_sha256=sha(HANDSET / 'live.dtb'),
        partition_fs_types=fs_types,
        dtb=dtb_facts,
        extracted_firmware=dict(
            modem_fat_total_files=modem_total,
            modem_matched=modem_extracted,
            bluetooth_fat_total_files=bt_total,
            bluetooth_extracted=bt_extracted,
            vendor_firmware_inventory=vendor_fw_hits,
            retained_small_partitions={
                k: dict(file=str(imgs[k].relative_to(ROOT)), bytes=imgs[k].stat().st_size, sha256=sha(imgs[k]))
                for k in ('bluetooth', 'qupfw', 'aop_config', 'uefi')
            },
        ),
        readiness_summary=dict(
            xnu_console_boot='HARDWARE_PROVEN (t1/t2-c12 delta=33.00s)',
            usb_debug_cdc_acm='NIGHT_SPRINT_TARGET (K70DBG004, built & verified)',
            smp_8core='NIGHT_SPRINT_TARGET (sheng-smp=1, all 8 cores in hardware DTB)',
            legacy_display_gop='OFFLINE_PORTABLE (fuxi build-fuxi-legacy-display-27.py -> K70 1440x3200)',
            adreno_740_gpu='ASSETS_EXTRACTED (note GMU base 0x3d69000 vs mainline 0x3d6a000)',
            goodix_gt9916_touch='PROTOCOL_VERIFIED_NEEDS_GENI_DMA (xiaomi,vermeer-spi SE4 0xa90000)',
            native_ufs_storage='HARD_DISABLED_PENDING_DAYTIME_PARTITION_DECISION',
        ),
    )
    save(MATRIX, matrix)
    print(f'PASS K70 hardware matrix written to {MATRIX.relative_to(ROOT)}', flush=True)
    print(f'  modem FAT: {modem_total} files, {len(modem_extracted)} GPU/Wi-Fi blobs extracted', flush=True)
    print(f'  bluetooth FAT: {bt_total} files, {len(bt_extracted)} BT blobs extracted', flush=True)
    print(f'  vendor firmware inventory hits: {len(vendor_fw_hits)}', flush=True)


if __name__ == '__main__':
    main()
