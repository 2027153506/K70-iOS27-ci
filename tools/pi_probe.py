"""Read-only queries. transport.py supplies a pinned ADB or Fastboot connection."""
import base64
import hashlib
import hmac
import re
import struct

PROPS = ('ro.product.device','ro.product.model','ro.soc.model','ro.build.version.incremental',
         'ro.build.version.release','ro.boot.flash.locked','ro.boot.vbmeta.device_state',
         'ro.boot.verifiedbootstate','ro.boot.slot_suffix','ro.boot.hardware.revision',
         'ro.boot.boot_devices','ro.board.platform','ro.product.cpu.abi')
PROBE = """uname -r
getconf PAGESIZE
grep -m1 '^Features' /proc/cpuinfo | tr ' ' '\\n' | grep -xE 'atomics|paca|pacg'
grep -E '^(MemTotal|MemAvailable):' /proc/meminfo
df -k /data
wm size
cat /sys/class/kgsl/kgsl-3d0/gpu_model 2>/dev/null; echo
dumpsys input | grep -iE '^[[:space:]]*(Device [0-9]+: |[0-9]+: )(goodix_ts|fts_ts|novatek|synaptics|xiaomi[_ -]touch)' | head -8
for name in boot_a boot_b init_boot_a init_boot_b vendor_boot_a vendor_boot_b dtbo_a dtbo_b userdata unixnu super; do
 if [ -b /dev/block/by-name/"$name" ]; then
   node=$(basename "$(readlink -f /dev/block/by-name/"$name")")
   sectors=$(cat /sys/class/block/"$node"/size 2>/dev/null)
   printf 'PART %s %s %s\\n' "$name" "$node" "$sectors"
   start=$(cat /sys/class/block/"$node"/start 2>/dev/null)
   blocksize=$(cat /sys/class/block/"$node"/../queue/logical_block_size 2>/dev/null)
   printf 'GEOM %s start512=%s logical=%s\\n' "$name" "$start" "$blocksize"
 fi
done
for name in /sys/class/input/input*/name; do
 case "$(cat "$name" 2>/dev/null)" in *goodix*|*Goodix*|*fts_ts*) readlink -f "$name";; esac
done
for item in /sys/bus/spi/devices/spi* /sys/bus/i2c/devices/*-005d /sys/class/drm/card*-DSI-*; do
 [ -e "$item" ] || continue
 printf 'BUS %s %s %s\\n' "$(readlink -f "$item")" "$(readlink -f "$item"/driver)" "$(cat "$item"/modalias 2>/dev/null)"
done
for item in /sys/class/drm/card*-DSI-*/{modes,panel_name,status} /sys/class/graphics/fb0/{name,virtual_size,bits_per_pixel,stride} /sys/class/backlight/*/max_brightness /sys/class/mi_display/disp-DSI-*/panel_info /sys/class/touch/touch_dev/{touch_vendor,touch_ic_name,touch_panel_vendor} /sys/class/power_supply/battery/capacity; do
 [ -r "$item" ] || continue
 printf 'PANEL %s %s\\n' "$item" "$(head -c 256 "$item" 2>/dev/null | tr '\\n' ' ')"
done
getevent -lp 2>/dev/null | awk '/^add device/{dev=$0;on=0} /name:.*(goodix_ts|fts_ts)/{on=1;print dev;print} on && /ABS_MT_|ABS_X |ABS_Y /{print}'
for k in ro.boot.panel_id ro.boot.display.panel ro.boot.dtbo_idx ro.boot.dtb_idx ro.boot.hwversion ro.boot.hwlevel ro.boot.hwc; do
 printf 'BOARD %s %s\\n' "$k" "$(getprop "$k")"
done
for f in /sys/firmware/fdt /proc/device-tree /sys/firmware/devicetree/base; do ls -ld "$f" 2>/dev/null; done
command -v su || true
echo K70_PROBE_DONE"""
GETVARS=('product','unlocked','secure','current-slot','hw-revision','max-download-size',
         'partition-size:boot_a','partition-size:boot_b','partition-size:userdata',
         'partition-size:dtbo_a','partition-size:dtbo_b','partition-size:unixnu')

def matches(serial, digest):
    return bool(re.fullmatch('[a-zA-Z0-9_-]{4,64}',serial)) and hmac.compare_digest(hashlib.sha256(serial.encode()).hexdigest(),digest)
def fastboot(run):
    data={}
    for key in GETVARS:
        rc,stdout,stderr=run(['getvar',key],6)
        if rc==0:
            match=re.search(r'(?:^|\s)'+re.escape(key)+r':[ \t]*([a-zA-Z0-9._-]+)',(stdout+stderr).decode(errors='replace'))
            if match: data[key]=match[1]
        if key=='product' and data.get('product')!='vermeer':
            return {'state':'PRODUCT_MISMATCH' if rc==0 else 'USB_NOT_READY'}
    return {'state':'FASTBOOT_READ','vars':data}


def identify(run, serial):
    rc,raw,_=run(['shell','getprop ro.product.device; getprop ro.product.model; getprop ro.serialno'])
    if rc or not raw.strip():
        return 'IDENTITY_UNAVAILABLE'
    if raw.decode(errors='replace').strip().splitlines()!=['vermeer','23113RKC6C',serial]:
        return 'PRODUCT_MISMATCH'
    return 'MATCH'


def android(run,serial):
    rc,raw,_=run(['shell','; '.join("getprop "+k for k in PROPS)])
    if rc: return {'state':'READ_INCOMPLETE'}
    props=dict(zip(PROPS,raw.decode(errors='replace').strip().splitlines()))
    if (props.get('ro.product.device'),props.get('ro.product.model'),props.get('ro.soc.model'))!=('vermeer','23113RKC6C','SM8550'):
        return {'state':'PRODUCT_MISMATCH'}
    rc,raw,_=run(['shell',PROBE],25)
    probe=raw.decode(errors='replace')
    if rc or 'K70_PROBE_DONE' not in probe or 'MemTotal:' not in probe:
        return {'state':'READ_INCOMPLETE'}
    data=dict(state='ANDROID_READ',props=props,readback=probe.replace(serial,'[redacted]'),fdt='unavailable')
    # Optional on an unprivileged Android shell.
    rc,raw,_=run(['exec-out','head','-c','4194304','/sys/firmware/fdt'],20)
    if rc==0 and 40<=len(raw)<=4194304 and raw[:4]==bytes.fromhex('d00dfeed') and struct.unpack('>I',raw[4:8])[0]==len(raw):
        data.update(fdt=hashlib.sha256(raw).hexdigest(),dtb=base64.b64encode(raw).decode('ascii'))
    return data
