"""Sanitize the stock Android FDT, and build a separate hardware DT for XNU."""
import os,re,subprocess,sys,tempfile
from pathlib import Path
from vermeer_map import (FW, ROOT, SRC, HANDSET, STOCK, LAB, REPORT, PORT, FDT, HW, WINDOW, PANEL, VERSION,
        sha, save, atomic, require, nodes, registers, inputs, spans, load)
from iphone import BOARD
SPI='/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000'
TOUCH=SPI+'/goodix@0'
SOC={'interrupt-controller@17100000':'interrupt-controller@17100000','ufshc@1d84000':'ufshc@1d84000',
     'phy@1d80000':'ufsphy_mem@1d80000','pinctrl@f000000':'pinctrl@f000000',
     'gpu@3d00000':'qcom,kgsl-3d0@3d00000','gmu@3d68000':'qcom,gmu@3d69000',
     'iommu@3da0000':'qcom,kgsl-iommu@3da0000','spi@a90000':SPI[5:]}
APPROVED={'':['compatible','model','qcom,msm-id','qcom,board-id'],'/memory':['reg']}
def firmware_input(live,stock):
    require(live[''].strings('model')==['Qualcomm Technologies, Inc. 8550 vermeer'] and
            live[''].cells('qcom,board-id')==[0x10008,0] and
            live[''].cells('qcom,msm-id')==[519,131072,519,65536,536,131072,536,65536],'unexpected board ids')
    require(set(stock['/chosen'].properties)=={'bootargs','phandle'},'extra chosen property')
    with tempfile.TemporaryDirectory(dir=LAB) as work:
        dtb=Path(work)/FDT.name
        dtb.write_bytes((STOCK/'merged.dtb').read_bytes())
        subprocess.run(['fdtput','-d',dtb,'/chosen','bootargs'],check=True)
        for path,keys in APPROVED.items():
            for key in keys:
                raw=live[path].properties[key]
                subprocess.run(['fdtput','-t','bx',dtb,path or '/',key,*[f'{x:x}' for x in raw]],check=True)
        result=nodes(dtb)
        require(set(result)==set(stock),'unexpected injected nodes')
        for k,n in stock.items():
            props=n.properties.copy()
            if k=='/chosen':props.pop('bootargs')
            for key in APPROVED.get(k,[]):props[key]=live[k].properties[key]
            require(props==result[k].properties,'unexpected property at '+k)
        require(set(result['/chosen'].properties)=={'phandle'},'unexpected boot arguments, initrd or seed')
        atomic(FDT,dtb.read_bytes())
def hardware_tree(live,stock):
    # 本机适配：暂存的 8 GiB DTS 必须排在 BOARD/'dts' 之前，dtc 的 include 才会
    # 解析到它而不是源树的 6 GiB 版本。暂存由 tools/local_dts.py 生成，
    # 它复制固定版源文件、应用 local-patches/dts-8gib-window.patch 并校验摘要，
    # 不改动源树。暂存缺失或不通过校验时本步必须失败，而不是悄悄用 6 GiB 版本。
    import local_machine as _lm
    stage=ROOT/_lm.DTS_STAGE_DIR/'dts'
    staged=stage/'vermeer.dts'
    require(staged.is_file(),'missing staged 8 GiB DTS; run tools/local_dts.py first')
    staged_text=staged.read_text(encoding='utf-8')
    require('<0x08 0xc0000000 0x02 0x00000000>' in staged_text,
            'staged DTS does not carry the 8 GiB window declaration')
    require('<0x08 0xc0000000 0x01 0x80000000>' not in staged_text,
            'staged DTS still carries the 6 GiB declaration')
    subprocess.run(['dtc','-I','dts','-O','dtb','-i',stage,'-i',BOARD/'dts','-i',SRC/'UniXNU-sm8550-common/dts',
                   '-i',PORT.parent/'vermeer-v57ap-input','-o',HW,PORT/'vermeer-cn.dts'],check=True)
    hw=nodes(HW)
    require(registers(hw['/memory@8c0000000'])==[WINDOW],'XNU memory')
    require(registers(hw['/reserved-memory/framebuffer@b8000000'])==registers(live['/reserved-memory/splash_region']),'XNU splash')
    require(hw['/psci'].strings('method')==live['/soc/psci'].strings('method')==['smc'],'PSCI')
    mpidr=lambda tree:sorted(n.cells('reg') for k,n in tree.items() if k.startswith('/cpus/cpu@') and k.count('/')==2 and n.enabled())
    require(mpidr(hw)==mpidr(live)==[[0,i<<8] for i in range(8)],'CPU count or affinity')
    reg={}
    for base,target in SOC.items():
        original='/soc/'+target
        n=hw['/soc/'+base];v=live[original]
        require(v.properties==stock[original].properties,'live/stock mismatch '+target)
        require(registers(n)==registers(v) and n.strings('reg-names')==v.strings('reg-names'),'resource mismatch '+base)
        if base.startswith('interrupt-controller'):
            require(n.enabled() and v.cells('redistributor-stride')==n.cells('redistributor-stride')==[0,262144],'GIC stride')
        else:require(not n.enabled(),'peripheral unexpectedly active: '+base)
        if n.cells('interrupts'):
            irq=n.cells('interrupts')
            require(len(irq)%4==0 and all(i==0 for i in irq[3::4]) and
                    [x for i,x in enumerate(irq) if i%4!=3]==v.cells('interrupts'),'IRQ mismatch '+base)
        reg[base]={'vendor':original,'names':v.strings('reg-names'),'reg':spans(registers(v)),'active_in_diagnostic':n.enabled()}
    require(not hw['/wlan'].enabled() and not hw['/bluetooth'].enabled(),'radio state')
    return hw,reg
def touch(live,stock,hw,assets):
    v=live[TOUCH]; n=hw['/soc/spi@a90000/goodix@0']
    require(v.properties==stock[TOUCH].properties and v.enabled() and not n.enabled(),'touch activation')
    for key in ['compatible','reg','spi-max-frequency','interrupts','goodix,irq-flags','goodix,config-name',
                'goodix,firmware-name','goodix,panel-max-x','goodix,panel-max-y','goodix,panel-max-p',
                'goodix,panel-max-w','goodix,super-resolution-factor']:
        require(n.properties[key]==v.properties[key],'touch '+key)
    ph={q.scalar('phandle'):q for q in live.values() if 'phandle' in q.properties}
    for key in ['goodix,irq-gpio','goodix,reset-gpio']:
        require(v.cells(key)[1:]==n.cells(key)[1:] and ph[v.cells(key)[0]] is live['/soc/pinctrl@f000000'],'GPIO')
    supplies={}
    for source,path in [('avdd','/regulator-touch-avdd'),('vdd','/regulator-touch-vdd')]:
        regulator=ph[v.scalar(source+'-supply')]
        for key in ['regulator-name','regulator-min-microvolt','regulator-max-microvolt']:
            require(hw[path].properties[key]==regulator.properties[key],'rail '+key)
        supplies[source]=[regulator.strings('regulator-name')[0],regulator.scalar('regulator-min-microvolt'),
                            regulator.scalar('regulator-max-microvolt')]
    mux={q.strings('pins')[0]:q.strings('function')[0] for link in live[SPI].cells('pinctrl-0')
         for q in ph[link].children if q.name=='mux'}
    require(mux=={'gpio'+str(44+i):'qup1_se4_l'+str(i) for i in range(4)},'pin mux')
    require(mux=={q.strings('pins')[0]:q.strings('function')[0] for q in hw['/soc/pinctrl@f000000/spi-active'].children},'candidate pins')
    info=assets['info']
    # 本机适配：本机是第三方 ROM，patch 固件在 patch_pid 字段写的是 GEST，
    # 紧跟其后的才是型号串 9916R（goodix_firmware_vermeer.bin offset 21892/21908）。
    # IC 身份由固件头独立确认：offset 8 = BERLIN、offset 17 = 9916R。
    # 这里按本机实测值断言，不照搬作者参数；IC 身份另由 firmware_identity 核验。
    import local_machine as _lm
    require(all(s in info for s in ['patch_pid:'+_lm.TOUCH_PATCH_PID,
            'patch_vid:'+_lm.TOUCH_PATCH_VID,'config_id:'+_lm.TOUCH_CONFIG_ID,
            'panel_name='+_lm.TOUCH_PANEL,'msmgpio  25 Edge','BOARD_INPUTS_OK']),'runtime identity')
    # IC 身份由固件头独立确认（goodix_firmware_vermeer.bin offset 8 = BERLIN、
    # offset 17 = 9916R），不依赖驱动报告的 patch_pid 字段；见 reports/H-*.md。
    return dict(patch_pid=_lm.TOUCH_PATCH_PID,patch_vid=_lm.TOUCH_PATCH_VID,
        config_id=_lm.TOUCH_CONFIG_ID,path=TOUCH,irq_gpio=25,
        reset_gpio=24,max_spi_hz=v.scalar('spi-max-frequency'),supply_constraints_uv=supplies,mux=mux,
        active_in_xnu=False,irq_trigger_verified_in_xnu=False)
def main():
    os.umask(0o077)
    LAB.mkdir(exist_ok=True,parents=True)
    live,stock,ram,assets,vendor=inputs()
    firmware_input(live,stock)
    hw,reg=hardware_tree(live,stock)
    info=touch(live,stock,hw,assets)
    report=dict(version=VERSION,dtb_index=2,dtbo_index=54,live_sha256=sha(HANDSET/'live.dtb'),
        firmware_dtb_sha256=sha(FDT),xnu_dtb_sha256=sha(HW),firmware_nodes=len(stock),
        live_properties_included=APPROVED,chosen_properties=['phandle'],cpu_mpidrs=[hex(i<<8) for i in range(8)],
        ram_window=spans([WINDOW])[0],peripherals=reg,psci='smc',touch=info,display=vendor[PANEL],
        asset_sha256={k:v['sha256'] for k,v in assets['inputs'].items()},ufs_enabled=False,
        runtime_tested=False,allow_boot=False)
    save(REPORT/'vermeer-board.json',report)
    print('PASS',len(stock),'firmware nodes,',len(reg),'checked devices, 8 CPUs, N11, 9916R, no active storage')
if __name__=='__main__':main()
