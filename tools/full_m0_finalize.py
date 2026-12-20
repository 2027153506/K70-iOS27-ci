#!/usr/bin/env python3
"""Finalize M0 K70 (vermeer) real-device hardware inventory JSON, Markdown report, and full-progress.json."""
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from bridge import REPORT, now, save
from vermeer_map import HANDSET, LAB, load, nodes, sha

ADB = '/opt/homebrew/bin/adb'
NUL = b'\x00'


def adb_su(cmd, timeout=30):
    p = subprocess.run([ADB, 'shell', 'su', '-c', cmd], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def decode_dtb_nodes():
    raw_tree = nodes(HANDSET / 'live.dtb')
    ph_map = {}
    for p, n in raw_tree.items():
        ph = n.properties.get('phandle') or n.properties.get('linux,phandle')
        if ph and len(ph) == 4:
            ph_map[struct.unpack('>I', ph)[0]] = p

    str_keys = {
        'compatible', 'status', 'label', 'clock-names', 'reg-names',
        'pinctrl-names', 'regulator-names', 'qcom,subsys-name',
        'qcom,mdss-dsi-panel-name', 'qcom,mdss-dsi-panel-type',
        'qcom,mdss-dsi-bl-pmic-control-type', 'goodix,avdd-name',
        'goodix,iovdd-name', 'nvmem-names', 'interrupt-names',
        'gpio-req-tbl-label', 'firmware-name', 'dma-names', 'interconnect-names',
        'clock-cntl-level',
    }

    def decode_prop(k, v):
        if k in str_keys or (v.endswith(NUL) and len(v) > 1 and not any(w in k for w in ('gpio', 'reg', 'interrupt', 'supply', 'phandle')) and all(32 <= b < 127 or b == 0 for b in v)):
            return [s.decode('utf-8', 'replace') for s in v.split(NUL) if s]
        if len(v) == 4:
            u = struct.unpack('>I', v)[0]
            if k.endswith('-supply') and u in ph_map:
                return {'phandle': u, 'target': ph_map[u]}
            return u
        if len(v) > 0 and len(v) % 4 == 0 and len(v) <= 96:
            vals = list(struct.unpack(f'>{len(v)//4}I', v))
            if 'gpio' in k and len(vals) % 3 == 0:
                triplets = []
                for i in range(0, len(vals), 3):
                    triplets.append({
                        'controller': ph_map.get(vals[i], hex(vals[i])),
                        'pin': vals[i + 1],
                        'flags': hex(vals[i + 2]),
                    })
                return triplets
            return vals
        return {'bytes': len(v), 'hex': v[:48].hex()}

    def dump(path):
        n = raw_tree.get(path)
        if not n:
            return None
        return {k: decode_prop(k, v) for k, v in sorted(n.properties.items())}

    out = {}
    targets = [
        '/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000',
        '/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0',
        '/soc/gpio_keys/vol_up',
        '/soc/qcom,spmi@c42d000/qcom,pmk8550@0/pon_hlos@1300',
        '/soc/qcom,spmi@c42d000/qcom,pmk8550@0/pon_hlos@1300/pwrkey',
        '/soc/qcom,spmi@c42d000/qcom,pmk8550@0/pon_hlos@1300/resin',
        '/soc/qcom,spmi@c42d000/qcom,pm8550b@7/qcom,hv-haptics@f000',
        '/soc/qcom,qupv3_2_geni_se@8c0000/i2c@880000',
        '/soc/qcom,qupv3_2_geni_se@8c0000/i2c@880000/aw882xx_smartpa@34',
        '/soc/qcom,qupv3_2_geni_se@8c0000/i2c@880000/aw882xx_smartpa@35',
        '/soc/qcom,qupv3_i2c_geni_se@9c0000/i2c@98c000/onsemi,ldo@35',
        '/soc/fingerprint_goodix',
        '/soc/qcom,cnss-qca-converged',
        '/soc/qcom,cnss-qca-converged/chip_cfg@0',
        '/soc/qcom,cnss-qca-converged/chip_cfg@1',
        '/soc/qcom,pcie@1c00000',
        '/soc/bt-qca-converged/bt_kiwi',
        '/soc/remoteproc-adsp@03000000',
        '/reserved-memory/adspslpi_region@9ea00000',
        '/reserved-memory/q6_adsp_dtb_region@9e980000',
        '/soc/qcom,vidc@aa00000',
        '/soc/qcom,kgsl-3d0@3d00000',
        '/soc/qcom,gmu@3d69000',
        '/soc/qcom,kgsl-iommu@3da0000',
        '/soc/qcom,mdss_mdp@ae00000',
        '/soc/qcom,mdss_dsi_ctrl0@ae94000',
    ]
    for p in targets:
        d = dump(p)
        if d is not None:
            out[p] = d

    # All cam-sensor nodes
    cams = {}
    for p in sorted(raw_tree):
        if 'cam-sensor' in p or re.search(r'/qcom,cci[0-2]@', p) and p.count('/') == 2:
            cams[p] = dump(p)
    out['camera_nodes'] = cams

    # Sound card / DAI links mentioning aw882xx or MI2S/TDM
    sound_nodes = {}
    for p, n in sorted(raw_tree.items()):
        comp = ' '.join(s.decode('utf-8', 'replace') for s in n.properties.get('compatible', b'').split(NUL) if s)
        if any(w in p.lower() or w in comp.lower() for w in ('sound', 'spf_core', 'wcd938x', 'rx-macro', 'tx-macro', 'va-macro', 'aw882')):
            if p.count('/') <= 4:
                sound_nodes[p] = dump(p)
    out['audio_nodes'] = sound_nodes

    # Find UART used by Bluetooth (qup serial with bluetooth/bt/wcn or SE14 @ 0x898000 / 0x994000 / etc.)
    bt_uarts = {}
    for p, n in sorted(raw_tree.items()):
        comp = ' '.join(s.decode('utf-8', 'replace') for s in n.properties.get('compatible', b'').split(NUL) if s)
        if 'serial' in p and ('geni' in comp or 'uart' in comp or 'hs-uart' in comp):
            st = [s.decode() for s in n.properties.get('status', b'ok\x00').split(NUL) if s]
            if st != ['disabled']:
                bt_uarts[p] = dump(p)
    out['active_uarts'] = bt_uarts
    return out


SUPP_SH = r'''
echo "===AUDIO_ROUTE==="
python3_or_awk=$(which awk 2>/dev/null)
grep -n -A 18 "PAL_DEVICE_OUT_SPEAKER</id>" /odm/etc/audio/sku_kalama/resourcemanager_kalama_mtp.xml 2>/dev/null | head -n 30
echo "---HANDSET---"
grep -n -A 18 "PAL_DEVICE_OUT_HANDSET</id>" /odm/etc/audio/sku_kalama/resourcemanager_kalama_mtp.xml 2>/dev/null | head -n 25
echo "---MIC---"
grep -n -A 18 "PAL_DEVICE_IN_HANDSET_MIC</id>" /odm/etc/audio/sku_kalama/resourcemanager_kalama_mtp.xml 2>/dev/null | head -n 25
echo "---MIXER_SPEAKER---"
grep -n -A 25 'path name="speaker"' /odm/etc/audio/sku_kalama/mixer_paths_kalama_mtp.xml 2>/dev/null | head -n 30
echo "---AW_DRV---"
cat /sys/bus/i2c/devices/2-0034/drv_ver 2>/dev/null
cat /sys/bus/i2c/devices/2-0034/re_show 2>/dev/null
cat /sys/bus/i2c/devices/2-0034/f0_show 2>/dev/null
sha256sum /odm/firmware/aw882xx_acf.bin 2>/dev/null
echo "===CAM_ACTIVE==="
ls -la /odm/lib64/camera/com.qti.sensormodule.* 2>/dev/null
dmesg 2>/dev/null | grep -iE "ovx8000|imx355|gc02m1|ov16a1q|gc16b3|cam_sensor_driver_cmd|cam-sensor" | head -n 25
echo "===BT_UART_TTY==="
ls -la /dev/ttyHS* /dev/btpower 2>/dev/null
getprop vendor.qcom.bluetooth.soc; getprop persist.vendor.qcom.bluetooth.soc; getprop ro.vendor.bluetooth.wipower
echo "===WIFI_BDF_DETAIL==="
ls -la /vendor/firmware_mnt/image/bd_n11* /vendor/firmware_mnt/image/amss* /vendor/firmware_mnt/image/m3* /vendor/firmware_mnt/image/phy_ucode* 2>/dev/null
echo "===FP_INFO==="
ls -la /sys/devices/platform/soc/soc:fingerprint_goodix/goodix_fp/ 2>/dev/null
echo "===END_SUPP2==="
'''


def main():
    os.umask(0o077)
    dtb_clean = decode_dtb_nodes()
    rc, out, err = adb_su(SUPP_SH, timeout=30)
    print(out)

    # Print key decoded DTB nodes
    for k in (
        '/soc/qcom,qupv3_2_geni_se@8c0000/i2c@880000/aw882xx_smartpa@34',
        '/soc/qcom,qupv3_2_geni_se@8c0000/i2c@880000/aw882xx_smartpa@35',
        '/soc/fingerprint_goodix',
        '/soc/qcom,cnss-qca-converged',
        '/soc/qcom,cnss-qca-converged/chip_cfg@0',
        '/soc/qcom,cnss-qca-converged/chip_cfg@1',
        '/soc/qcom,pcie@1c00000',
        '/soc/bt-qca-converged/bt_kiwi',
        '/soc/remoteproc-adsp@03000000',
        '/reserved-memory/adspslpi_region@9ea00000',
        '/reserved-memory/q6_adsp_dtb_region@9e980000',
        'active_uarts',
    ):
        if k in dtb_clean:
            print(f'\n=== CLEAN DTB: {k} ===')
            print(json.dumps(dtb_clean[k], indent=2)[:2500])

    # Merge into reports/full-m0-k70-hw-inventory.json
    inv_path = REPORT / 'full-m0-k70-hw-inventory.json'
    inv = load(inv_path)
    inv['dtb_decoded_exact'] = dtb_clean
    inv['live_supplemental_2'] = out.splitlines()
    save(inv_path, inv)
    print('\nUPDATED reports/full-m0-k70-hw-inventory.json', flush=True)


if __name__ == '__main__':
    main()
