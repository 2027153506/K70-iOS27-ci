"""K70 driver inputs, never system credentials or user files. All copies stay private."""
import json,sys,re
from pathlib import Path
from bridge import locked_main, target, now, save, atomic, PRIVATE, REPORT, capture_name
from transport import route
from validate import require,digest

FILES={
  '/odm/firmware/': ['goodix_cfg_group_vermeer.bin','goodix_cfg_group_vermeer_SelfDis.bin',
                      'goodix_firmware_vermeer.bin','vermeer_thp_config.ini'],
  '/vendor/firmware/':['a740_sqe.fw','a740_zap.elf','a740_zap.mdt','a740_zap.b00','a740_zap.b01','a740_zap.b02','gmu_gen70200.bin'],
  '/odm/etc/':['mdss_dsi_n11_42_02_0a_dsc_cmd_mi.xml']
}
INFO=r"""id -u
for k in chip_info driver_info irq_info; do
 head -c 1200 /sys/devices/platform/goodix_ts.0/$k | grep -E '^(rom_pid|rom_vid|patch_pid|patch_vid|sensorid|config_id|config_version|DriverVersion|irq|state):'
done
cat /sys/class/mi_display/disp-DSI-0/panel_info
cat /sys/class/mi_display/disp-DSI-0/panel_build_id
cat /sys/class/kgsl/kgsl-3d0/gpu_available_frequencies; echo
grep -i 'xiaomi_tpgoodix_ts' /proc/interrupts
grep -iE 'framebuffer|a90000.spi|splash|mdss_mdp|kgsl|gmu|gpucc|ufshc|System RAM' /proc/iomem
ls -ld /sys/class/kgsl/kgsl-3d0/device/of_node /sys/bus/spi/devices/spi0.0/of_node
sha256sum /vendor/lib/modules/goodix_core.ko
echo BOARD_INPUTS_OK"""
def snapshot(run,serial):
    def text(cmd):
        rc,b,_=run(['exec-out',cmd],12)
        require(not rc,'read failed')
        return b.decode(errors='replace').strip().replace(serial,'[redacted]')
    import local_machine
    require(text('getprop ro.build.version.incremental')==local_machine.VERSION,'OS changed')
    info=text(INFO)
    require(info.startswith('0\n') and info.endswith('BOARD_INPUTS_OK'),'peripheral capture failed')
    artifacts={}
    hashes={}
    for prefix,names in FILES.items():
        for f in names:
            src=prefix+f
            check=text('sha256sum '+src).split()[0]
            require(re.fullmatch('[0-9a-f]{64}',check),'no input '+f)
            rc,buf,_=run(['exec-out','head','-c','4194304',src],12)
            require(not rc and 0<len(buf)<4194304 and digest(buf)==check,'input differs: '+f)
            hashes[f]=dict(bytes=len(buf),sha256=check,source=src)
            artifacts[f]=buf
    return dict(state='ASSETS_VERIFIED',time=now(),inputs=hashes,info=info,artifacts=artifacts)
def main():
    r=route(target(),read=snapshot,usb_only=True,allow_fastboot=False)
    if r['state']!='ASSETS_VERIFIED':
        print(r['state']); return 1
    folder=PRIVATE/capture_name('android')/'board-assets'
    for name,blob in r.pop('artifacts').items(): atomic(folder/name,blob)
    save(folder/'capture.json',r)
    print(r['state'],len(r['inputs']),r['info'][:410])
    return 0
if __name__=='__main__':sys.exit(locked_main(main))
