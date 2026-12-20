"""Additional read-only vermeer diagnostics via serial-checked USB, no personal input events."""
import hashlib, time, sys, json
from bridge import PRIVATE, REPORT, locked_main, target, now, save, atomic, capture_name
from transport import route
from validate import require

NODES = r"""
echo '=== Android kernel view ==='
cat /proc/partitions 2>/dev/null | grep -E ' (sda|sda28|sda29|sde|sde14|sde44|sde24|sde54|sde18|sde48|sde30|sde59)$'
for x in /sys/block/sda/sda29/size /sys/block/sda/sda29/start /sys/block/sda/queue/logical_block_size /sys/block/sde/sde14/size /sys/class/block/sda29/size /sys/dev/block/8:29/size /proc/device-tree/model /proc/device-tree/compatible /proc/device-tree/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/status /proc/device-tree/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0/compatible; do
 printf 'NODE %s ' "$x"
 head -c 300 "$x" 2>&1 | tr '\000' ' '
 echo
done
echo '=== Touch and panel ==='
cat /proc/bus/input/devices 2>/dev/null | awk -v RS= '/goodix_ts/{print}' | grep -E '^[INPSH]:'
ls -l /sys/class/input/event7/device /sys/bus/spi/devices/spi0.0/driver /sys/bus/spi/devices/spi0.0/of_node
for f in /sys/class/drm/card0-DSI-1/panel_name /sys/class/drm/card0-DSI-1/modes /sys/class/mi_display/disp-DSI-0/panel_info /sys/class/graphics/fb0/stride /sys/class/backlight/panel0-backlight/max_brightness /sys/class/power_supply/battery/capacity; do
 printf 'NODE %s ' "$f"
 head -c 400 "$f" 2>&1 | tr '\n' ' '
 echo
done
dumpsys battery | grep -E 'level:|USB powered:|temperature:'
dumpsys display | grep -E 'DisplayDeviceInfo\{|mDisplayDeviceInfo=|mActiveModeId=|mSupportedModes=|mDefaultModeId=|mActiveSfDisplayMode=' | grep -E '1440|1080|ModeId' | head -10 | cut -c1-2500
dumpsys SurfaceFlinger --display-id | sed -n 's/.*displayName=//p' | head -4
getprop | grep -iE '^\[[a-z._0-9]*(panel|dsi|touchpanel|touch_ic|displayfeature\.version|board_id|boot\.ddr|boot\.hardware\.sku|boot\.product\.hardware\.sku|boot\.hwid|boot\.display|boot\.dtbo_idx|boot\.dtb_idx)[a-z0-9._]*\]' | cut -c1-200
for f in /vendor/lib/modules /vendor_dlkm/lib/modules /odm/lib/modules /odm_dlkm/lib/modules /vendor/firmware /vendor/etc /odm/etc; do
 echo "FILES $f"
 ls "$f" 2>/dev/null | grep -Ei 'goodix|vermeer|touch|panel|n11|adreno.*74|a740|gmu|gen7|adreno.*fw' | head -60
done
echo '=== available device tree ==='
ls -ld /sys/firmware/fdt /sys/firmware/devicetree/base/model /proc/device-tree/soc
ls /proc/device-tree/ 2>/dev/null | head -40
ls /sys/class/mi_display/disp-DSI-0/ 2>/dev/null | head -50
ls /sys/class/drm/card0-DSI-1/ 2>/dev/null | head -60
ls /dev/block/by-name/ 2>/dev/null | grep -E '^(boot_[ab]|dtbo_[ab]|vendor_boot_[ab]|super|userdata|unixnu|persist|recovery_[ab])$'
echo K70_HW_DONE
"""
def capture(run,serial):
    rc, raw, _=run(['shell',NODES],35)
    if rc or not raw.rstrip().endswith(b'K70_HW_DONE'): return {'state':'READ_INCOMPLETE'}
    data={'state':'HW_READ','time':now(),'nodes':raw.decode(errors='replace').replace(serial,'[redacted]')}
    # Measure a single downlink stream without reading private files or writing anything.
    size=4*1024*1024
    start=time.monotonic()
    rc, buf, _=run(['exec-out','head','-c',str(size),'/dev/zero'],30)
    elapsed=time.monotonic()-start
    if rc==0 and len(buf)==size and not any(buf):
        data['read_test']={'bytes':size,'seconds':round(elapsed,4),'MiB_s':round(size/(2**20*elapsed),2),
                           'pattern':'zero','direction':'handset-to-mac','transport':'adb-shell exec over USB'}
    return data
def main():
    result=route(target(),read=capture,allow_fastboot=False,usb_only=True)
    print({k:v for k,v in result.items() if k!='nodes'})
    if result['state']!='HW_READ': return 1
    save(PRIVATE/capture_name('android')/'hardware.json',result)
    return 0
if __name__=='__main__': sys.exit(locked_main(main))
