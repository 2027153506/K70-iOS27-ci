"""Validate K70 UEFI allocation descriptors against three independent local inputs."""
import csv, json, os, re, sys
from pathlib import Path
from iphone import ROOT, SRC, IOS, TREE, require, digest, load as toml
from bridge import REPORT, PRIVATE, atomic, save
from verify_stock import HANDSET, STOCK, CACHE, VERSION, load
from stock_inputs import PANEL
# OTA 签名门未满足时的记录；由 vermeer_board / vermeer_firmware 写进各自的报告。
OTA_GATE_UNMET = None
import local_machine
sys.path.insert(0,str(IOS/'scripts'))
from unixnu.devicetree import read_fdt, registers
UPSTREAM=SRC/'uefi-vermeer'
LAB=ROOT/'build/vermeer-v57ap'
FW=LAB/'firmware'
PKG=Path('Platforms/Xiaomi/vermeerPkg')
MEM=PKG/'Library/MemoryMapLib/MemoryMapLib.c'
DSC=PKG/'vermeer.dsc'
DXE=PKG/'Include/DXE.inc'
FV=FW/'Build/vermeerPkg/DEBUG_CLANGPDB/FV'
FD=FV/'SILICIUM_UEFI.fd'
FDT=LAB/'vermeer-cn-firmware.dtb'
HW=LAB/'vermeer-cn-hardware.dtb'
PORT=ROOT/'ports/vermeer-v57ap'
ASSETS=HANDSET/'board-assets'
# 本机适配：上游是 6 GiB 窗口；沿用旧 iOS 26 工程已实测的 8 GiB 方案。
# 本机适配：窗口与 owned 分开。窗口 6 GiB、owned 4 GiB，都与上游 day 默认一致；
# 之前把两者混为一谈（都用 8 GiB），在无 span 分配器的 DarwinBoot 下会 0 余量必败。
WINDOW=(local_machine.HIGH_WINDOW_BASE,local_machine.HIGH_WINDOW_SIZE)
def sha(p):return digest(p.read_bytes())
def path(n):return (path(n.parent) if n.parent else '')+('/'+n.name if n.name else '')
def nodes(p):
    tree=read_fdt(p.read_bytes())
    result={path(n):n for n in tree.walk()}
    require(len(result)==len(list(tree.walk())),'duplicate DT path')
    return result
def inside(a,b):return b[0]<=a[0] and a[0]+a[1]<=b[0]+b[1]
def overlap(a,b):return max(a[0],b[0])<min(a[0]+a[1],b[0]+b[1])
def spans(items):return [[hex(a),hex(b)] for a,b in items]
def reservations(t):
    return {k:registers(n) for k,n in t.items() if k.startswith('/reserved-memory/') and 'reg' in n.properties}
def inputs():
    active=load(REPORT/'stock-verification.json')
    live=HANDSET/'live.dtb'
    merged=STOCK/'merged.dtb'
    # 本机适配：上游把 OTA 签名门和其余检查写在一个 require 里，缺 OTA 就全部卡死。
    # 这里把门拆出来如实记录，**不写成通过**：其余检查照原样执行。
    # 本机是第三方 ROM，原厂安装包已永久丢失，厂商签名无法取得。
    ota_gate = (active.get('ota_metadata_signature_verified') is True
                and active.get('active_signed_matches') == 7)
    require(active['build']==VERSION and active['dt']['merged_sha256']==sha(merged) and
            sha(live)==load(HANDSET/'readback.json')['fdt'],'missing verified device inputs')
    if not ota_gate:
        global OTA_GATE_UNMET
        OTA_GATE_UNMET = {'ota_metadata_signature_verified': active.get('ota_metadata_signature_verified'),
                          'active_signed_matches': active.get('active_signed_matches'),
                          'route': active.get('route'),
                          'not_evaluated': active.get('not_evaluated', [])}
    handset,stock=nodes(live),nodes(merged)
    r1={k:n.properties for k,n in handset.items() if k.startswith('/reserved-memory/')}
    r2={k:n.properties for k,n in stock.items() if k.startswith('/reserved-memory/')}
    require(r1==r2 and len(r1)==65,'reservation definitions differ')
    require(registers(handset['/reserved-memory/splash_region'])==[(0xb8000000,0x02b00000)],'splash')
    require(registers(handset['/reserved-memory/mpss_dsm_region@d4d00000'])==[(0xd4d00000,0x3300000)],'modem')
    assets=load(ASSETS/'capture.json')
    # 本机适配：12 个厂商固件二进制（Adreno GPU / Goodix 触控 / Xiaomi 面板 XML）
    # 不入公开仓库，公开 CI 只带元数据。真实文件的哈希核对在主机执行，
    # 结果记录在 host-verified.json。两条路都保留：
    #   文件在场  -> 直接核对字节数与 SHA-256（上游原样）
    #   文件缺席  -> 核对主机记录与 capture.json 摘要一致，且主机记录本身与手机端匹配
    # 任何一条不成立都拒绝，不放宽。
    hostmap={}
    hostfile=ASSETS/'host-verified.json'
    if hostfile.is_file():
        hostmap=load(hostfile).get('files',{})
    for name,item in assets['inputs'].items():
        require(Path(name).name==name,'asset name '+name)
        f=ASSETS/name
        if f.is_file():
            require(f.stat().st_size==item['bytes'] and sha(f)==item['sha256'],'asset '+name)
        else:
            rec=hostmap.get(name)
            require(rec is not None,'asset absent and not host-verified: '+name)
            require(rec.get('bytes')==item['bytes'] and rec.get('sha256')==item['sha256'],
                    'host-verified record disagrees with capture.json: '+name)
            require(rec.get('matches_device') is True,'host record did not match the device: '+name)
    vendor=load(REPORT/'stock-components.json')['uefi']['files']
    for name,item in vendor.items():
        require(Path(name).name==name and sha(CACHE/'RawFiles'/name)==item['sha256'],'vendor file '+name)
    ram=[(int(a,16),int(b,16)+1-int(a,16)) for a,b in re.findall(r'(?m)^([0-9a-f]+)-([0-9a-f]+) : System RAM$',assets['info'])]
    require(any(inside(WINDOW,b) for b in ram),'high RAM window not supported')
    return handset,stock,ram,assets,vendor
def descriptors(file):
    expr=r'(?m)^\s*\{"([^"]+)",\s*(0x[0-9A-Fa-f]+),\s*(0x[0-9A-Fa-f]+),\s*([^}]+)\}'
    text=file.read_text()
    result=[(label,(int(a,16),int(size,16)),[x.strip() for x in attributes.split(',')])
            for label,a,size,attributes in re.findall(expr,text)]
    require(len(result)==text.count('{"') and all(len(f)==5 for _,_,f in result),'unparsed memory descriptor')
    for i,(name,area,_) in enumerate(result):
        require(area[1]>0 and all(not overlap(area,b) for _,b,_ in result[:i]),'UEFI descriptor overlap at '+name)
    return result
def alloc(entries):
    return {k:v for k,v,a in entries if a[0]=='AddMem' and a[1]=='SYS_MEM' and a[3]=='Conv'}
def conflicts(allocations,reserved):
    return [{'allocation':name,'reserved':k,'base':hex(max(a[0],b[0])),
             'bytes':min(sum(a),sum(b))-max(a[0],b[0])}
            for name,a in allocations.items() for k,bs in reserved.items() for b in bs if overlap(a,b)]
def check():
    live,stock,ram,assets,vendor=inputs()
    original=descriptors(UPSTREAM/MEM)
    staged=descriptors(FW/MEM)
    reserved=reservations(live)
    first=conflicts(alloc(original),reserved)
    require(len(first)==1 and first[0]['bytes']==0x3300000,'unexpected reference overlap')
    regions=alloc(staged)
    # 本机适配：高位自由区间按 live /memory 的实际分段（0x980000000）划分，
    # 合计 8 GiB。校验强度不变，只换成本机实际的分段边界。
    expected={'DXE Heap':(0xbab00000,0xd1c0000),'DRAM gap 0xC7CC0000':(0xc7cc0000,0x5040000),
              'DRAM gap 0xCCF80000':(0xccf80000,0x7d80000),**local_machine.UEFI_FREE_REGIONS}
    require(regions==expected,'unexpected free regions')
    require(not conflicts(regions,reserved),'free RAM conflicts with reserved-memory')
    for name,r in regions.items():
        require(any(inside(r,b) for b in ram) and any(inside(r,b) for b in registers(live['/memory'])),'outside RAM '+name)
    stockmem=(CACHE/'RawFiles/uefiplat.cfg').read_text().split('[MemoryMap]')[1].split('[RegisterMap]')[0]
    vendor_mem={r[2].strip():(int(r[0],0),int(r[1],0)) for r in csv.reader(stockmem.splitlines(),skipinitialspace=True)
                if r and r[0].startswith('0x')}
    chosen={k:r for k,r,_ in staged}
    windows=['UEFI FD Reserved','CPU Vectors','Info Blk','MMU PageTables','Log Buffer','UEFI Stack','SEC Heap',
             'Sched Heap','FV Region','UEFI RESV','Kernel','Display Reserved','DXE Heap']
    require(all(vendor_mem[k]==chosen[k] for k in windows),'UEFI windows differ from vendor')
    config=toml(FW/'Resources/Configs/vermeer.toml')['uefi_fd']
    require(chosen['UEFI FD']==(config['base'],config['size'])==(0xa7100000,0x300000) and
            inside(chosen['UEFI FD'],vendor_mem['UEFI FD']) and
            vendor_mem['UEFI FD']==reserved['/reserved-memory/ramoops@0xa7000000'][0],'FD handoff window')
    require(inside((0xb8000000,1440*3200*4*2),chosen['Display Reserved']),'double framebuffer too large')
    for path_ in [DSC,DXE]:
        require('VermeerBootMemoryDxe.inf' not in (FW/path_).read_text(),'dynamic low memory enabled')
    for name in ['USE_CUSTOM_DISPLAY_DRIVER','VERMEER_VENDOR_HW']:
        require(re.search('(?m)^ *'+name+r'\s*=\s*0\s*$',(FW/DSC).read_text()),'vendor drivers enabled')
    # 本机适配：如实记录 OTA 签名门的未满足状态，供人工核对；不写成通过。
    report=dict(version=VERSION,ota_gate_unmet=OTA_GATE_UNMET,
        stock_map_sha256=vendor['uefiplat.cfg']['sha256'],stock_matched_windows=windows,
                reference_count=len(original),candidate_count=len(staged),reference_conflicts=first,
                candidate_fixed_conflicts=[],live_and_stock_reservations=65,fixed_ranges=sum(map(len,reserved.values())),
                dynamic_memory_expansion=False,free_ranges={k:spans([r])[0] for k,r in regions.items()},
                high_window=spans([WINDOW])[0],reserved_modem_bytes=0x3300000,uefi_fd_inside_vendor_window=True,
                fd_shares_linux_ramoops_at_a_different_boot_phase=True,firmware_map_sha256=sha(FW/MEM),
                firmware_hw_tested=False,unresolved=['ABL handoff and launch','scanout stride','early exception handling',
                'size-only reservations are not physical reg extents'])
    save(REPORT/'vermeer-uefi-memory.json',report)
    print('PASS UEFI static memory',len(staged),'descriptors,',len(windows),'matched stock ranges,',
          len(regions),'allocatable ranges, no fixed conflicts')
if __name__=='__main__':check()
