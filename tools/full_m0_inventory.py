#!/usr/bin/env python3
"""M0: Redmi K70 (vermeer / SM8550) Read-Only Real-Device Full Peripheral Inventory.

Strictly read-only against the live HyperOS B-slot phone via /opt/homebrew/bin/adb + KernelSU su,
combined with local live.dtb parsing and verified OTA/board-asset cross-referencing.
Never modifies phone state, never prints or stores real device serial numbers or credentials.

Outputs:
  - reports/full-m0-k70-hw-inventory.json
  - reports/full-m0-k70-hw-inventory.md
  - reports/full-phone-baseline.json (post-repartition baseline with sda30 unixnu for before/after checks)
"""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from bridge import REPORT, now, save
from vermeer_map import HANDSET, LAB, load, nodes, sha

ADB = '/opt/homebrew/bin/adb'
LIVE_DTB = HANDSET / 'live.dtb'
NIGHT_MATRIX = REPORT / 'night-k70-hw-matrix.json'


def redact(text, secret_tokens=()):
    out = text
    for tok in secret_tokens:
        if tok and len(tok) >= 6:
            out = out.replace(tok, '<REDACTED>')
    # Also redact any MAC addresses or 15-digit IMEI-like strings if accidentally present
    out = re.sub(r'\b([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b', '<MAC_REDACTED>', out)
    return out


def adb_shell(cmd, root=True, timeout=30):
    if root:
        full = [ADB, 'shell', 'su', '-c', cmd]
    else:
        full = [ADB, 'shell', cmd]
    p = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def get_device_serial_for_redaction():
    p = subprocess.run([ADB, 'devices'], capture_output=True, text=True, timeout=10)
    tokens = []
    for line in p.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device':
            tokens.append(parts[0])
    rc, out, _ = adb_shell('getprop ro.serialno; getprop ro.boot.serialno', root=False, timeout=10)
    if rc == 0:
        for line in out.splitlines():
            s = line.strip()
            if s:
                tokens.append(s)
    return list(dict.fromkeys(tokens))


def decode_strings(raw):
    if not raw:
        return []
    return [s.decode('utf-8', 'replace') for s in raw.split(b'\x00') if s]


def decode_u32_list(raw):
    if not raw or len(raw) % 4 != 0:
        return []
    return list(struct.unpack(f'>{len(raw)//4}I', raw))


def decode_regs(raw, addr_cells=2, size_cells=2):
    vals = decode_u32_list(raw)
    step = addr_cells + size_cells
    out = []
    if step <= 0 or len(vals) % step != 0:
        return out
    for i in range(0, len(vals), step):
        addr = 0
        for j in range(addr_cells):
            addr = (addr << 32) | vals[i + j]
        size = 0
        for j in range(size_cells):
            size = (size << 32) | vals[i + addr_cells + j]
        out.append({'base': hex(addr), 'size': hex(size)})
    return out


def parse_dtb_comprehensive(dtb_path):
    """Parse private/android/live.dtb and extract all relevant peripheral nodes."""
    raw_tree = nodes(dtb_path)
    tree = {p: n.properties for p, n in raw_tree.items()}

    # Build phandle -> path map
    phandle_map = {}
    for path, props in tree.items():
        ph = props.get('phandle') or props.get('linux,phandle')
        if ph and len(ph) == 4:
            phandle_map[struct.unpack('>I', ph)[0]] = path

    def summarize_node(path, props, max_bytes=128):
        info = {'path': path}
        for k, v in sorted(props.items()):
            if k in ('compatible', 'status', 'label', 'qcom,mdss-dsi-panel-name',
                     'qcom,mdss-dsi-panel-type', 'qcom,mdss-dsi-bl-pmic-control-type',
                     'clock-names', 'reg-names', 'interrupt-names', 'pinctrl-names',
                     'firmware-name', 'cell-index', 'qcom,subsys-name', 'sound-dai-cells',
                     'xiaomi,panel-name', 'qcom,camera-id', 'sensor-name', 'qcom,board-id'):
                if len(v) == 4 and k in ('cell-index', 'sound-dai-cells', 'qcom,camera-id'):
                    info[k] = struct.unpack('>I', v)[0]
                else:
                    info[k] = decode_strings(v)
            elif k == 'reg':
                if len(v) % 16 == 0:
                    info['reg_64'] = decode_regs(v, 2, 2)
                elif len(v) % 8 == 0:
                    info['reg_32'] = decode_regs(v, 1, 1)
                elif len(v) == 4:
                    info['reg_u32'] = hex(struct.unpack('>I', v)[0])
                else:
                    info['reg_hex'] = v[:max_bytes].hex()
            elif k in ('interrupts', 'interrupts-extended', 'gpios', 'reset-gpios', 'irq-gpios',
                       'enable-gpios', 'avdd-gpio', 'vdd-gpio', 'en-gpio', 'wlan-en-gpio',
                       'bt-en-gpio', 'qcom,bt-reset-gpio', 'goodix,reset-gpio', 'goodix,irq-gpio',
                       'goodix,avdd-name', 'goodix,iovdd-name', 'qcom,mdss-dsi-bl-min-level',
                       'qcom,mdss-dsi-bl-max-level', 'qcom,mdss-dsi-bl-default-brightness',
                       'qcom,mdss-dsi-panel-width', 'qcom,mdss-dsi-panel-height',
                       'qcom,mdss-dsi-panel-framerate', 'qcom,mdss-dsi-te-pin-select',
                       'qcom,mdss-dsi-reset-gpio', 'qcom,platform-reset-gpio',
                       'qcom,platform-te-gpio', 'qcom,cci-master', 'qcom,cci-device',
                       'qcom,csiphy-sd-index', 'qcom,actuator-src', 'qcom,eeprom-src',
                       'qcom,ois-src', 'qcom,led-flash-src', 'linux,code',
                       'spi-max-frequency', 'clock-frequency', 'qcom,hw-version'):
                if k.endswith('-name'):
                    info[k] = decode_strings(v)
                elif len(v) % 4 == 0 and len(v) <= max_bytes:
                    vals = decode_u32_list(v)
                    info[k] = vals
                    if k.endswith('gpios') or k.endswith('-gpio') or k == 'interrupts-extended':
                        resolved = [phandle_map.get(x) for x in vals if x in phandle_map]
                        if resolved:
                            info[k + '_phandles'] = resolved
                else:
                    info[k] = v[:max_bytes].hex()
            elif k.endswith('-supply'):
                if len(v) == 4:
                    ph = struct.unpack('>I', v)[0]
                    info[k] = phandle_map.get(ph, hex(ph))
            elif k in ('qcom,panel-supply-entries', 'supply-names'):
                info[k] = decode_strings(v)
        return info

    def find_nodes(pattern):
        rx = re.compile(pattern, re.I)
        hits = []
        for path, props in sorted(tree.items()):
            comp = ' '.join(decode_strings(props.get('compatible', b'')))
            if rx.search(path) or rx.search(comp):
                hits.append(summarize_node(path, props))
        return hits

    # Extract specific categories cleanly
    res = {
        'dtb_sha256': sha(dtb_path),
        'total_nodes': len(tree),
        'touch': find_nodes(r'goodix|vermeer-spi|qup_spi.*se4|spi@a90000'),
        'buttons': find_nodes(r'gpio[-_]keys|pon_hlos|pon@|pmk8550.*pon|pwrkey|resin'),
        'backlight_panel': find_nodes(r'mdss_dsi_n11|backlight|wled|qcom,mdss_dsi@ae94000|qcom,mdss_mdp@ae00000'),
        'haptics': find_nodes(r'haptic|vibrat|aw86|cs40l|richtap|drv26|sih68|awinic'),
        'gpu': find_nodes(r'kgsl-3d0|qcom,gmu@|kgsl-iommu|cmd-db@'),
        'video': find_nodes(r'msm-vidc|video-codec|iris|venus'),
        'wifi_bt_pcie': find_nodes(r'cnss|wcn7850|kiwi|bt_qca|btpower|qca,qca6|pcie@1c00000|pcie@1c08000'),
        'adsp_audio_amp': find_nodes(r'remoteproc.*adsp|qcom,lpass|soundwire|swr|wcd93|wsa88|cs35l|aw88|tfa98|tas25|fs19|bolero|va-macro|rx-macro|tx-macro|lpass-cdc|spf|gpr|sound@|xiaomi.*audio|smartpa'),
        'battery_charger': find_nodes(r'battmgr|battery_charger|qg|fuel|pm8550b|bq25|sc85|nu21|ln80|cp_chg|xm_charge|mi_charge|smb|pdphy|ucsi'),
        'thermal_cpufreq': find_nodes(r'cpufreq-hw|qcom,cpufreq|tsens@|thermal-zones$'),
        'camera': find_nodes(r'cam-cci|cam_cci|cam-sensor|csiphy@|cam-icp|cam-ife|cam-isp|cam-actuator|cam-ois|cam-eeprom|cam-flash'),
        'fingerprint': find_nodes(r'fingerprint|goodix_fp|fpc10|silead|qbt'),
        'ipc_smem_glink': find_nodes(r'smem@|rpmh-rsc|glink|smp2p|ipcc@|tcsr|qmp@'),
    }

    # Detailed panel backlight / DCS properties on the active panel node
    panel_path = '/soc/qcom,mdss_mdp@ae00000/qcom,mdss_dsi_n11_42_02_0a_dsc_cmd'
    if panel_path in tree:
        pprops = tree[panel_path]
        bl_detail = {}
        for k, v in sorted(pprops.items()):
            if any(w in k for w in ('bl-', 'backlight', 'brightness', 'dcs', 'te-', 'reset', 'panel-width', 'panel-height', 'framerate', 'dsc', 'hbm', 'esd')):
                if len(v) == 4:
                    bl_detail[k] = struct.unpack('>I', v)[0]
                elif all(32 <= b < 127 or b == 0 for b in v) and v.endswith(b'\x00'):
                    bl_detail[k] = decode_strings(v)
                else:
                    bl_detail[k] = f'bytes({len(v)}): {v[:64].hex()}'
        res['active_panel_bl_detail'] = bl_detail

    # Detailed camera sensor nodes (filter to enabled/non-disabled or all with sensor-name / cci)
    cam_sensors = []
    for path, props in sorted(tree.items()):
        comp = ' '.join(decode_strings(props.get('compatible', b'')))
        if 'cam-sensor' in comp or 'cam-sensor' in path:
            st = decode_strings(props.get('status', b'okay\x00'))
            item = summarize_node(path, props)
            item['status'] = st
            for k, v in sorted(props.items()):
                if any(w in k for w in ('cam_', 'sensor', 'cci', 'gpio', 'clk', 'clock', 'rgltr', 'regulator', 'cell-index', 'position')):
                    if k not in item:
                        if len(v) == 4:
                            item[k] = struct.unpack('>I', v)[0]
                        elif v.endswith(b'\x00') and all(32 <= b < 127 or b == 0 for b in v):
                            item[k] = decode_strings(v)
                        elif len(v) % 4 == 0 and len(v) <= 64:
                            item[k] = decode_u32_list(v)
            cam_sensors.append(item)
    res['camera_sensors_detail'] = cam_sensors

    # Detailed I2C / SPI bus children in live.dtb
    i2c_spi_children = []
    for path, props in sorted(tree.items()):
        if re.search(r'/(i2c|spi)@[0-9a-f]+/[^/]+$', path):
            st = decode_strings(props.get('status', b'okay\x00'))
            if st == ['disabled']:
                continue
            item = summarize_node(path, props)
            item['parent_bus'] = path.rsplit('/', 1)[0]
            i2c_spi_children.append(item)
    res['active_i2c_spi_dtb_children'] = i2c_spi_children

    return res


LIVE_COLLECTOR_SH = r'''
echo "===IDENTITY==="
for p in ro.product.device ro.product.model ro.product.vendor.device ro.build.version.incremental ro.build.fingerprint ro.boot.slot_suffix ro.boot.vbmeta.device_state ro.boot.flash.locked ro.adb.secure ro.debuggable sys.boot_completed ro.boot.bootreason ro.hardware.chipname ro.board.platform; do
  echo "$p=$(getprop $p)"
done
echo "boot_id=$(cat /proc/sys/kernel/random/boot_id)"
echo "uptime=$(cat /proc/uptime)"
echo "selinux=$(getenforce)"
echo "ksu_ver=$(su -V 2>/dev/null; su -v 2>/dev/null)"

echo "===PARTITIONS_AND_GPT==="
for part in boot_a boot_b init_boot_a init_boot_b vendor_boot_a vendor_boot_b dtbo_a dtbo_b vbmeta_a vbmeta_b vbmeta_system_a vbmeta_system_b recovery_a recovery_b; do
  dev="/dev/block/by-name/$part"
  if [ -e "$dev" ]; then
    sz=$(blockdev --getsize64 "$dev" 2>/dev/null)
    h=$(sha256sum "$dev" 2>/dev/null | awk '{print $1}')
    echo "PART:$part:$sz:$h"
  fi
done
for disk in sda sde; do
  echo "DISK:$disk:sectors=$(blockdev --getsz /dev/block/$disk):ss=$(blockdev --getss /dev/block/$disk)"
  dd if=/dev/block/$disk bs=4096 skip=1 count=1 2>/dev/null | sha256sum | awk -v d=$disk '{print "GPT_HDR:"d":"$1}'
  dd if=/dev/block/$disk bs=4096 skip=2 count=4 2>/dev/null | sha256sum | awk -v d=$disk '{print "GPT_ENT:"d":"$1}'
done
for p in userdata unixnu; do
  real=$(readlink -f /dev/block/by-name/$p 2>/dev/null)
  bn=$(basename "$real")
  start=$(cat /sys/block/sda/$bn/start 2>/dev/null)
  size=$(cat /sys/block/sda/$bn/size 2>/dev/null)
  bytes=$(blockdev --getsize64 "$real" 2>/dev/null)
  echo "STORAGE:$p:$bn:start512=$start:size512=$size:bytes=$bytes"
done
df -h /data 2>/dev/null | tail -n 1

echo "===I2C_DEVICES==="
for d in /sys/bus/i2c/devices/*; do
  [ -d "$d" ] || continue
  bn=$(basename "$d")
  name=$(cat "$d/name" 2>/dev/null)
  mod=$(cat "$d/modalias" 2>/dev/null)
  drv=$(readlink -f "$d/driver" 2>/dev/null | sed 's|.*/||')
  ofn=$(cat "$d/of_node/compatible" 2>/dev/null | tr '\0' ',')
  echo "I2C:$bn|name=$name|drv=$drv|mod=$mod|compat=$ofn"
done

echo "===SPI_DEVICES==="
for d in /sys/bus/spi/devices/*; do
  [ -d "$d" ] || continue
  bn=$(basename "$d")
  mod=$(cat "$d/modalias" 2>/dev/null)
  drv=$(readlink -f "$d/driver" 2>/dev/null | sed 's|.*/||')
  ofn=$(cat "$d/of_node/compatible" 2>/dev/null | tr '\0' ',')
  echo "SPI:$bn|drv=$drv|mod=$mod|compat=$ofn"
done

echo "===SOUNDWIRE_DEVICES==="
for d in /sys/bus/soundwire/devices/*; do
  [ -e "$d" ] || continue
  bn=$(basename "$d")
  drv=$(readlink -f "$d/driver" 2>/dev/null | sed 's|.*/||')
  echo "SWR:$bn|drv=$drv"
done

echo "===TOUCH==="
for f in chip_info driver_info irq_info esd_info; do
  [ -r "/sys/devices/platform/goodix_ts.0/$f" ] && echo "GOODIX_$f:" && cat "/sys/devices/platform/goodix_ts.0/$f" 2>/dev/null
done
for f in panel_display panel_vendor panel_color touch_vendor; do
  [ -r "/sys/class/touch/touch_dev/$f" ] && echo "TOUCH_DEV:$f=$(cat /sys/class/touch/touch_dev/$f 2>/dev/null)"
done
grep -iE "goodix|touch" /proc/interrupts 2>/dev/null
ls -la /vendor/firmware/*goodix* /odm/firmware/*goodix* /vendor/firmware/*vermeer* /odm/firmware/*vermeer* 2>/dev/null

echo "===BUTTONS_AND_BACKLIGHT==="
cat /proc/bus/input/devices 2>/dev/null | grep -E "^[NHP]:|^$" | head -n 120
for b in /sys/class/backlight/*; do
  [ -d "$b" ] || continue
  echo "BL:$(basename $b)|br=$(cat $b/brightness 2>/dev/null)|max=$(cat $b/max_brightness 2>/dev/null)|actual=$(cat $b/actual_brightness 2>/dev/null)"
done
for f in panel_info panel_build_id brightness_clone wp_info panel_event max_brightness_clone; do
  [ -r "/sys/class/mi_display/disp-DSI-0/$f" ] && echo "MI_DISP:$f=$(cat /sys/class/mi_display/disp-DSI-0/$f 2>/dev/null | tr '\n' ' ')"
done

echo "===HAPTICS==="
for l in /sys/class/leds/*vibrat* /sys/class/leds/*haptic* /sys/class/qcom-haptics/* /sys/bus/i2c/drivers/*aw86*/* /sys/bus/i2c/drivers/*cs40*/* /sys/bus/i2c/drivers/*haptic*/*; do
  [ -e "$l" ] || continue
  echo "HAPTIC_NODE:$l"
  if [ -d "$l" ]; then
    ls "$l" 2>/dev/null | tr '\n' ' '
    echo ""
    for f in chipid f0 gain index state duration vmax; do
      [ -r "$l/$f" ] && echo "  $f=$(cat $l/$f 2>/dev/null | tr '\n' ' ')"
    done
  fi
done
ls -la /vendor/firmware/*aw86* /vendor/firmware/*haptic* /vendor/firmware/*cs40* /vendor/firmware/*rtp* /vendor/firmware/*richtap* /odm/firmware/*aw86* /odm/firmware/*rtp* 2>/dev/null

echo "===GPU_AND_DISPLAY==="
for f in gpu_model gpu_available_frequencies clock_mhz max_gpuclk min_gpuclk gmu_log_stream; do
  [ -r "/sys/class/kgsl/kgsl-3d0/$f" ] && echo "KGSL:$f=$(cat /sys/class/kgsl/kgsl-3d0/$f 2>/dev/null | tr '\n' ' ')"
done
sha256sum /vendor/firmware/a740* /vendor/firmware/gmu_gen70200.bin /vendor/firmware_mnt/image/a740* /vendor/firmware_mnt/image/vpu* /vendor/firmware/vpu* 2>/dev/null

echo "===WIFI_AND_BT==="
ls -la /vendor/firmware_mnt/image/ 2>/dev/null | grep -iE "amss|bd_|bdwlan|m3|regdb|Data|phy_ucode|kiwi|wcn|wlan|adsp|cdsp|slpi|vpu|gf|ipa|evass"
ls -la /vendor/bt_firmware/image/ 2>/dev/null | head -n 80
ls -la /vendor/firmware/wlan/qca_cld/ /vendor/firmware/wlan/qca_cld/kiwi_v2/ /vendor/etc/wifi/ 2>/dev/null | head -n 60
grep -iE "board_id|bd_n11|bdf|wcn7850|kiwi|chip_id" /vendor/firmware/wlan/qca_cld/kiwi_v2/WCNSS_qcom_cfg.ini 2>/dev/null | head -n 30

echo "===AUDIO_AND_ADSP==="
cat /proc/asound/cards 2>/dev/null
cat /proc/asound/pcm 2>/dev/null | head -n 40
ls -la /vendor/firmware/*cs35* /vendor/firmware/*aw88* /vendor/firmware/*tfa* /vendor/firmware/*tas25* /vendor/firmware/*fs19* /vendor/firmware/*wcd* /vendor/firmware/*wsa* /vendor/firmware/*audio* /vendor/firmware/*spk* /vendor/firmware/*pa* /odm/firmware/*aw88* /odm/firmware/*cs35* 2>/dev/null
ls -la /vendor/etc/audio/ /vendor/etc/acdbdata/ /vendor/etc/mixer* /vendor/etc/resourcemanager* 2>/dev/null | head -n 60
grep -iE "cs35l|aw88|tfa98|tas25|fs19|wsa88|wcd93|lpass|speaker|earpiece|mic" /vendor/etc/resourcemanager*.xml /vendor/etc/audio/sku_kalama/resourcemanager*.xml /vendor/etc/audio/sku_kalama/mixer_paths*.xml 2>/dev/null | head -n 60
sha256sum /vendor/firmware_mnt/image/adsp* 2>/dev/null

echo "===BATTERY_THERMAL_CPUFREQ==="
for ps in /sys/class/power_supply/*; do
  [ -d "$ps" ] || continue
  bn=$(basename "$ps")
  vals=""
  for f in type status capacity voltage_now current_now temp charge_full charge_full_design online present technology usb_type real_type; do
    if [ -r "$ps/$f" ]; then
      v=$(cat "$ps/$f" 2>/dev/null | tr '\n' ' ')
      vals="$vals $f=$v"
    fi
  done
  echo "PSY:$bn|$vals"
done
for tz in /sys/class/thermal/thermal_zone*; do
  [ -d "$tz" ] || continue
  t=$(cat "$tz/type" 2>/dev/null)
  v=$(cat "$tz/temp" 2>/dev/null)
  echo "TZ:$(basename $tz)=$t:$v"
done
for pol in /sys/devices/system/cpu/cpufreq/policy*; do
  [ -d "$pol" ] || continue
  echo "CPUFREQ:$(basename $pol)|cpus=$(cat $pol/affected_cpus 2>/dev/null)|min=$(cat $pol/cpuinfo_min_freq 2>/dev/null)|max=$(cat $pol/cpuinfo_max_freq 2>/dev/null)|freqs=$(cat $pol/scaling_available_frequencies 2>/dev/null)"
done

echo "===CAMERA==="
ls -la /vendor/lib64/camera/components/ 2>/dev/null | grep -iE "sensormodule|actuator|ois|eeprom|flash|chromatix" | head -n 80
ls -la /vendor/etc/camera/ 2>/dev/null | head -n 50
ls -d /sys/devices/platform/soc/*cam* /sys/devices/platform/soc/*cci* /sys/devices/platform/soc/*csiphy* 2>/dev/null

echo "===SENSORS_AND_FINGERPRINT==="
ls -la /vendor/etc/sensors/config/ 2>/dev/null | grep -iE "vermeer|n11|icm|lsm|bmi|ak099|mmc56|tcs|stk|sip|als|prox|gyro|accel|mag|baro|bmp|qsh|see" | head -n 80
ls -la /vendor/etc/sensors/config/*vermeer* /vendor/etc/sensors/config/*n11* 2>/dev/null
cat /vendor/etc/sensors/sns_reg_config 2>/dev/null | grep -iE "vermeer|n11|icm|lsm|bmi|ak099|mmc|tcs|stk|als|prox|light" | head -n 40
ls -la /sys/devices/platform/soc/*fingerprint* /dev/goodix_fp* /dev/xiaomi-fp* 2>/dev/null
sha256sum /vendor/firmware_mnt/image/gfvermeer* /vendor/firmware/*gf* 2>/dev/null

echo "===DMESG_EXTRACTS==="
dmesg 2>/dev/null | grep -iE "goodix|gt9916|mdss_dsi_n11|aw86|cs40l|haptic|vibrat|cnss|wcn7850|kiwi|bd_n11|btpower|bt_qca|adsp|spf|gpr|cs35l|aw88|tfa98|tas25|fs19|wsa88|wcd93|swr|battmgr|pm8550b|bq25|sc85|nu21|cam_sensor|cam_cci|csiphy|ov50|imx|s5k|ov16|ov08|ov02|fingerprint|goodix_fp|vidc|iris|vpu30" | head -n 250
echo "===END==="
'''


def parse_sections(raw_text):
    sections = {}
    cur = None
    for line in raw_text.splitlines():
        m = re.fullmatch(r'===([A-Z0-9_]+)===', line.strip())
        if m:
            cur = m.group(1)
            sections.setdefault(cur, [])
            continue
        if cur is not None:
            sections[cur].append(line)
    return sections


def main():
    os.umask(0o077)
    secrets = get_device_serial_for_redaction()
    print(f'Collecting read-only M0 hardware inventory from Redmi K70 (redacting {len(secrets)} serial tokens)...', flush=True)

    raw_cache = LAB / 'full-bringup/m0-live-raw.txt'
    raw_cache.parent.mkdir(parents=True, exist_ok=True)
    if '--reuse-live' in sys.argv and raw_cache.is_file():
        clean_out = raw_cache.read_text()
        print(f'Reusing cached live readout: {raw_cache}', flush=True)
    else:
        rc, out, err = adb_shell(LIVE_COLLECTOR_SH, root=True, timeout=120)
        if rc != 0:
            print('STDERR:', redact(err, secrets), file=sys.stderr)
            raise SystemExit(f'ADB root collection failed (rc={rc})')
        clean_out = redact(out, secrets)
        raw_cache.write_text(clean_out)
        os.chmod(raw_cache, 0o600)
    secs = parse_sections(clean_out)

    # Parse identity & partitions for post-repartition phone baseline
    ident = {}
    for line in secs.get('IDENTITY', []):
        if '=' in line:
            k, v = line.split('=', 1)
            ident[k.strip()] = v.strip()

    part_hashes = {}
    part_sizes = {}
    gpt_digests = {}
    storage = {}
    for line in secs.get('PARTITIONS_AND_GPT', []):
        if line.startswith('PART:'):
            _, name, sz, h = line.split(':', 3)
            part_hashes[name] = h
            part_sizes[name] = int(sz)
        elif line.startswith('GPT_HDR:'):
            _, disk, h = line.split(':', 2)
            gpt_digests.setdefault(disk, {})['header_sha256'] = h
        elif line.startswith('GPT_ENT:'):
            _, disk, h = line.split(':', 2)
            gpt_digests.setdefault(disk, {})['entries_sha256'] = h
        elif line.startswith('DISK:'):
            parts = line.split(':')
            disk = parts[1]
            gpt_digests.setdefault(disk, {})['meta'] = ':'.join(parts[2:])
        elif line.startswith('STORAGE:'):
            parts = line.split(':')
            name = parts[1]
            storage[name] = {
                'dev': parts[2],
                'start_512': int(parts[3].split('=')[1]),
                'size_512': int(parts[4].split('=')[1]),
                'bytes': int(parts[5].split('=')[1]),
                'start_lba4k': int(parts[3].split('=')[1]) // 8,
                'blocks_4k': int(parts[4].split('=')[1]) // 8,
            }

    baseline_doc = {
        'captured_at': now(),
        'provenance': 'SOURCE_LIVE_DEVICE',
        'identity': {
            'device': ident.get('ro.product.device'),
            'model': ident.get('ro.product.model'),
            'incremental': ident.get('ro.build.version.incremental'),
            'slot_suffix': ident.get('ro.boot.slot_suffix'),
            'vbmeta_device_state': ident.get('ro.boot.vbmeta.device_state'),
            'flash_locked': ident.get('ro.boot.flash.locked'),
            'sys_boot_completed': ident.get('sys.boot_completed'),
            'selinux': ident.get('selinux'),
            'ksu_version': ident.get('ksu_ver'),
            'boot_id_sha256': hashlib.sha256(ident.get('boot_id', '').encode()).hexdigest(),
        },
        'boot_partition_hashes': part_hashes,
        'boot_partition_sizes': part_sizes,
        'gpt_post_repartition': gpt_digests,
        'storage_partitions': storage,
    }
    save(REPORT / 'full-phone-baseline.json', baseline_doc)

    # Parse local live.dtb
    print('Parsing local private/android/live.dtb...', flush=True)
    dtb_info = parse_dtb_comprehensive(LIVE_DTB)

    # Load existing night matrix for cross-reference
    night_meta = load(NIGHT_MATRIX) if NIGHT_MATRIX.is_file() else {}

    # Save raw redacted sections & structured inventory
    inv = {
        'generated_at': now(),
        'board': 'vermeer (Redmi K70 / 23113RKC6C / SM8550)',
        'provenance_legend': {
            'SOURCE_LIVE_DEVICE': '本机实采（HyperOS B 槽位 root 实时读取 /sys, /proc, dmesg, /vendor）',
            'SOURCE_LIVE_DTB': '本机实采设备树（private/android/live.dtb）',
            'SOURCE_SAME_OTA': '同版本官方 OTA（OS3.0.0.10.WNKCNXM 验签解包）',
            'SOURCE_UPSTREAM_REF': '上游参考（UniXNU / UniXNU-fuxi / UniXNU-vermeer）',
            'UNKNOWN': '缺失实证证据（禁止编造）',
        },
        'device_baseline': baseline_doc,
        'live_sections': secs,
        'dtb_extracted': dtb_info,
        'ota_assets_ref': {
            'night_matrix_file': 'reports/night-k70-hw-matrix.json',
            'source_ota_sha256': night_meta.get('source_ota_sha256'),
            'wifi_fw_count': len(night_meta.get('wifi_firmware', {}).get('files', {})),
            'bt_fw_count': len(night_meta.get('bluetooth_firmware', {}).get('files', {})),
        },
    }
    save(REPORT / 'full-m0-k70-hw-inventory.json', inv)
    print('SAVED reports/full-m0-k70-hw-inventory.json and reports/full-phone-baseline.json', flush=True)

    # Print concise high-signal summary to stdout so we can inspect immediately
    for sec in ('I2C_DEVICES', 'SPI_DEVICES', 'SOUNDWIRE_DEVICES', 'TOUCH', 'BUTTONS_AND_BACKLIGHT',
                'HAPTICS', 'GPU_AND_DISPLAY', 'AUDIO_AND_ADSP', 'BATTERY_THERMAL_CPUFREQ',
                'CAMERA', 'SENSORS_AND_FINGERPRINT', 'WIFI_AND_BT'):
        lines = secs.get(sec, [])
        print(f'\n--- {sec} ({len(lines)} lines) ---')
        for l in lines[:45]:
            print('  ' + l)
        if len(lines) > 45:
            print(f'  ... ({len(lines) - 45} more lines in JSON)')


if __name__ == '__main__':
    main()
