"""Offline verification. Requires one prior successful K70 Android capture."""
import hashlib, json, re, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path.insert(0, str(root / 'tools'))
from validate import require, PHONE, load
from board import query

base = root/'src/UniXNU-vermeer'
reference = base/'firmware/dtb/vermeer.dtb'
stock = root/'private/android/live.dtb'
report = root/'reports'
out = root/'build'/here.name
out.mkdir(exist_ok=True, parents=True)
def run(*args):
    return subprocess.check_output([str(x) for x in args], text=True).strip()
def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()
def read(f):
    return json.loads(f.read_text())

capture = root/'private/android/readback.json'
d = read(capture)
board = read(report/'android-board.json')
conf = load(root/'build/iphone-config/vermeer/board.toml')
pre = read(report/'iphone-preflight.json')
require(d['state']==board['mode']=='ANDROID_READ' and d['route']==board['route'], 'Android capture')
require(conf['board']['os_profile']==board['target']==PHONE and pre['phone']=='iPhone18,3' and
        pre['effective_config_equal'] and pre['ordered_patch_hashes_equal'], 'iPhone profile mismatch')
props=d['props']
require([props[k] for k in ('ro.product.device','ro.product.model','ro.soc.model')]==
        ['vermeer','23113RKC6C','SM8550'], 'device mismatch')
raw=d['readback']
require('K70_PROBE_DONE' in raw and '"goodix_ts"' in raw and
        re.search(r'(?m)^BUS \S*/ac0000\.qcom,qupv3_1_geni_se/a90000\.spi/spi_master/spi0/spi0\.0 /sys/bus/spi/drivers/xiaomi,vermeer-spi(?: spi:vermeer-spi)?\s*$',raw),
        'missing matching SPI binding or Goodix input')
width,height=map(int,re.search(r'Physical size: (\d+)x(\d+)',raw).groups())
def axis(key):
    pairs=re.findall(r'ABS_MT_'+key+r'\s*:.*?min (-?\d+), max (\d+)',raw)
    require(len(pairs)==1 and pairs[0][0]=='0','ambiguous or offset axis '+key)
    return int(pairs[0][1])
x,y,slots=axis('POSITION_X'),axis('POSITION_Y'),axis('SLOT')+1
require(sha(stock)==d['fdt']==board['fdt'],'live FDT digest')
require(sha(reference)=='b983bc0d5d3b21b3eeb6dd2cb1531082501228a724815cbc3112f842fd7a958c','unknown stock reference')
wrapper='/soc/qcom,qupv3_1_geni_se@ac0000'
engine='/spi@a90000'
old=wrapper+engine
extra=root/'private/android/hardware.json'
hw=read(extra)
require(hw['route']==d['route'] and hw['state']=='HW_READ','supplemental capture required')
require(any('/sys/bus/spi/devices/spi0.0/of_node -> ' in line and
            line.strip().endswith('/firmware/devicetree/base'+old+'/goodix@0')
            for line in hw['nodes'].splitlines()),'live SPI to device tree binding')
new='/soc'+engine
contact='/goodix@0'
require(query(stock,old,'status') in ('ok','okay') and query(stock,wrapper+'/i2c@a90000','status')=='disabled','reference bus')
scale=int(query(stock,old+contact,'goodix,super-resolution-factor','u'))
require((width*scale,height*scale,slots)==(x+1,y+1,10),'input bounds inconsistent')
entry=out/'vermeer-v57ap.dts'
entry.write_text('/include/ "vermeer.dts"\n/include/ "vermeer-input.dtsi"\n')
dtb=out/'vermeer-v57ap.dtb'
run('dtc','-I','dts','-O','dtb','-i',base/'dts','-i',root/'src/UniXNU-sm8550-common/dts','-i',here,'-o',dtb,entry)
for path in (new,new+contact):
    require(query(dtb,path,'status')=='disabled','unsafe activation')
require(query(dtb,new,'reg','x')=='0 a90000 0 4000' and query(stock,old,'reg','x')=='a90000 4000','SPI window')
require(query(dtb,new,'compatible')==query(stock,old,'compatible'),'controller')
for key,kind in [('reg','x'),('compatible','s'),('goodix,firmware-name','s'),('goodix,config-name','s'),('spi-max-frequency','u'),('goodix,panel-max-x','u'),
                 ('goodix,panel-max-y','u'),('goodix,super-resolution-factor','u')]:
    a=query(stock,old+contact,key,kind)
    require(a is not None and a==query(dtb,new+contact,key,kind),key)
require([int(query(dtb,new+contact,'goodix,panel-max-'+k,'u')) for k in 'xy']==[x,y],'live range differs')
require(query(stock,old+contact,'goodix,irq-gpio','u').split()[1:]==['25','8200'] and
        query(stock,old+contact,'goodix,reset-gpio','u').split()[1:]==['24','0'],'live touch GPIO')
require(query(dtb,new,'interrupts','u')=='0 357 4 0' and query(stock,old,'interrupts','u')=='0 357 4','SE4 interrupt')
require(query(dtb,new+contact,'goodix,irq-gpio','u').split()[1:]==['25','8200'] and
        query(dtb,new+contact,'goodix,reset-gpio','u').split()[1:]==['24','0'],'candidate GPIO')
require(query(dtb,'/soc/pinctrl@f000000','phandle','u')==query(dtb,new+contact,'goodix,irq-gpio','u').split()[0],'GPIO phandle')
original=root/'build/dt/vermeer.dtb' 
for node in ['/soc/ufshc@1d84000','/soc/gmu@3d6a000','/memory@8c0000000','/reserved-memory/framebuffer@b8000000']:
    value=query(original,node,'reg','x')
    require(value and query(dtb,node,'reg','x')==value,'unexpected difference '+node)

(out/'geometry.h').write_text(''.join(f'#define {k} {v}u\n' for k,v in
                              [('WIDTH',width),('HEIGHT',height),('SCALE',scale),('SLOTS',slots)]))
cflags=['-std=c11','-Wall','-Wextra','-Werror','-I',out,here/'coordinates.c']
host=out/'geometry-test'
obj=out/'vermeer-coordinates.arm64e.o'
run('clang',*cflags,'-DK70_TEST','-o',host)
test=run(host)
run('clang','-isysroot',run('xcrun','--sdk','iphoneos','--show-sdk-path'),'-target','arm64e-apple-ios27.0','-ffreestanding','-fno-stack-protector',*cflags,'-c','-o',obj)
require('arm64e' in run('file',obj) and '_vermeer_native_point' in run('nm','-g',obj),'arm64e symbol')
require(not run('nm','-u',obj),'unexpected runtime dependency')
record=dict(capture=board['time'],capture_sha256=sha(capture),supplement_sha256=sha(extra),of_node=old+contact,profile=PHONE,version=board['os'],
            native_px=[width,height],observed_mt_max=[x,y],slots=slots,units_per_pixel=scale,
            spi_binding='xiaomi,vermeer-spi',input_name='goodix_ts',usb_link_bps=board['usb_link_bps'],
            dtb_sha256=sha(dtb),obj_sha256=sha(obj),reference_dtb_sha256=sha(reference),host_test=test,
            reference_only=[],live_fdt=board['fdt'],
            enabled=False,driver_tested=False,linked_to_xnu=False,booted=False)
(report/'vermeer-v57ap-input.json').write_text(json.dumps(record,indent=2)+'\n')
print(test)
print(run('file',obj))
print('PASS disabled SPI candidate with protected UFS, GMU, memory and framebuffer ranges')
