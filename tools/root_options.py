"""Offline capacity and dependency tests. No deployment, no USB connection, no policy changes."""
from collections import deque
import hashlib
import os
import plistlib
import struct
import sys

from diagnostic_kernel import STAGE, NATIVE, CLT_REF
from handoff import CODE
from iphone import KIT, DECODED, PROFILE, POLICY
from ksu_check import LAB as KSU
from prelink_phone import build, fileset_ids, count_sites
from vermeer_map import ROOT, REPORT, HANDSET, STOCK, PORT, load, save, sha, nodes, require
from verify_storage import audit_fileset
from unixnu.kernel import check_prelink_regressions
from unixnu.util import Error

USB = ('com.apple.iokit.IOUSBHostFamily', 'com.apple.driver.usb.AppleUSBXHCI',
       'com.apple.driver.usb.AppleSynopsysUSBXHCI', 'com.apple.driver.usb.AppleUSBHub',
       'com.apple.driver.usb.AppleUSBHostCompositeDevice', 'com.apple.iokit.IOUSBMassStorageDriver',
       'com.apple.iokit.IOSCSIArchitectureModelFamily', 'com.apple.iokit.IOSCSIBlockCommandsDevice')
CASES = {'diagnostic': (), 'scsi-only': USB[-2:], 'usb-storage-only': USB[-3:], 'usb-lab': USB}
ZERO = hashlib.sha256(bytes(4096)).digest()


def count_pages(table):
    require(len(table) and len(table)%32 == 0, 'misaligned block hash table')
    pages = runs = 0
    previous = False
    for (digest,) in struct.iter_unpack('32s',table):
        occupied = digest != ZERO
        pages += occupied
        runs += occupied and not previous
        previous = occupied
    return pages, runs


def capacity():
    loader = load(REPORT/'vermeer-loader.json')
    require(loader['packed_loader_header']==sha(CODE/'PackedRamdisk.h') and
            loader['packed_driver_header']==sha(STAGE/'drivers/RamBlock/SparseDisk.h') and
            loader['packed_test_sha256']==sha(PORT/'host-ramdisk.cpp') and
            loader['packed_ramdisk_limit']==256<<20, 'recheck sparse input boundary')
    volumes = {}
    for name in ('OS','SystemOS'):
        report = load(REPORT/('vermeer-root-'+name+'.json'))
        table = (ROOT/report['table_file']).read_bytes()
        ref = (POLICY/name/'manifest.header.bin').read_bytes()
        require(report['real_c_signature_and_block_verification'] and report['block_bytes']==4096 and
                report['table_sha256']==hashlib.sha256(table).hexdigest()==ref[88:120].hex() and
                len(table)==report['blocks_verified']*32 and report['image_bytes']==4096*report['blocks_verified'],
                'block table provenance')
        pages,runs = count_pages(table)
        volumes[name] = dict(blocks=len(table)//32,nonzero_pages=pages,nonzero_bytes=pages*4096,
                             nonzero_extents=runs,zero_pages=len(table)//32-pages)
    minimum = sum(v['nonzero_bytes'] for v in volumes.values())
    trial = load(REPORT/'vermeer-boot-trial.json')
    return dict(volumes=volumes,nonzero_page_bytes=minimum,format='DBRDISK1',
                lower_bound_excludes_tables_headers_and_runtime=True,
                packed_input_limit=loader['packed_ramdisk_limit'],
                fastboot_download_limit=int(trial['getvar']['max-download-size']),
                unified_adt_region_bytes=int(load(REPORT/'vermeer-board.json')['ram_window'][1],0),
                fits_sparse_input=minimum<=loader['packed_ramdisk_limit'],
                data_driver_is_not_a_root_provider=True)


def usb_board():
    base = '/soc/ssusb@a600000'
    path = base+'/dwc3@a600000'
    a=nodes(HANDSET/'live.dtb')
    latest=KSU/'after-ksu.dtb'
    require(sha(latest)==load(REPORT/'ksu-board.json')['after_sha256'],'KSU board snapshot')
    phandles={n.scalar('phandle'):k for k,n in a.items() if 'phandle' in n.properties}
    core=a[path]
    phys=[phandles[x] for x in core.cells('usb-phy')]
    smmu=phandles[core.cells('iommus')[0]]
    compare=[base,path,*phys,smmu,phandles[a[base].cells('extcon')[0]]]
    for f in (STOCK/'merged.dtb', HANDSET/'after-menu.dtb', latest):
        other=nodes(f)
        require(all(a[k].enabled() and a[k].properties==other[k].properties for k in compare),
                'K70 USB topology differs '+f.name)
    require(core.strings('compatible')==['snps,dwc3'] and core.strings('dr_mode')==['otg']
            and core.cells('reg')==[0xa600000,0xd93c] and len(phys)==2, 'DWC3 platform')
    return dict(controller=path,compatible=core.strings('compatible'),mode=core.strings('dr_mode')[0],
                phy_nodes=phys,iommu=smmu,compared_nodes=len(compare),compared_trees=4,
                firmware_description_only=True,external_device_tested=False)


def dependency_path(entries,source,target):
    queue=deque([(source,[source])])
    seen={source}
    while queue:
        current,trail=queue.popleft()
        if current==target:
            return trail
        for name in sorted(entries.get(current,{}).get('OSBundleLibraries',{})):
            if name not in seen:
                queue.append((name,trail+[name]))
                seen.add(name)
    return []


def prelink_comparison():
    sys.path.insert(0,str(KIT))
    from kc_image import Image
    require(sha(DECODED)==PROFILE['kernel']['prelink']['kernelcache_sha256'],'kernel input')
    im=Image(DECODED.read_bytes())
    info=next(s for s in im.sections if s['segment']=='__PRELINK_INFO' and s['name']=='__info')
    entries=plistlib.loads(im.read(info['va'],info['size']).rstrip(b'\0'))['_PrelinkInfoDictionary']
    by_id={e['CFBundleIdentifier']:e for e in entries}
    policy=load(POLICY/'prelink-regression.json')
    native=load(REPORT/'vermeer-native.json')
    summaries={}
    ids={}
    for tag,extras in CASES.items():
        row=load(REPORT/('iphone-prelink-'+tag+'.json'))
        file=ROOT/row['candidate']
        require(file==ROOT/'build/iphone-prelink'/tag/'kernel.experimental.macho' and
                row['native_sha256']==sha(NATIVE)==native['kernel_sha256'] and
                not row['allow_boot'] and not row['allow_flash'], 'unqualified variant')
        raw=load(file.with_suffix('.json'))
        require(sha(file)==row['sha256']==raw['candidate_sha256'] and
                row['kernelcache_sha256']==policy['kernelcache_sha256'], 'prelink inputs')
        ids[tag]=set(fileset_ids(file))
        require(ids['diagnostic']<=ids[tag] and set(extras)<=ids[tag] and
                len(ids[tag])==row['retained_kexts']+1, 'missing or extra variant dependencies')
        require(audit_fileset(file.read_bytes(),native)['returns_false_before_io'],'unexpected UFS entry')
        error=None
        try:
            check_prelink_regressions(raw,policy)
        except Error as exc:
            error=str(exc)
        require(row['policy_pass']==(error is None) and row['policy_failure']==error and
                row['missing']==count_sites(raw['missing']) and row['stubbed']==count_sites(raw['stubbed']),
                'unreproducible prelink decision')
        summaries[tag]=dict(extra_roots=list(extras),kexts=row['retained_kexts'],missing=row['missing'],
                            stubbed=row['stubbed'],policy_pass=row['policy_pass'],sha256=row['sha256'],
                            added_kexts=sorted(ids[tag]-ids['diagnostic']),
                            missing_by_owner={k:sum(v.values()) for k,v in raw['missing'].items()})
    blockers=set(summaries['usb-storage-only']['missing_by_owner'])-set(summaries['diagnostic']['missing_by_owner'])
    chains=[dependency_path(by_id,USB[-3],owner) for owner in sorted(blockers)]
    require(all(path and set(path)<=ids['usb-storage-only'] for path in chains),'unexplained dependency')
    return dict(variants=summaries,missing_dependency_paths=chains,policy_sha256=sha(POLICY/'prelink-regression.json'),
                real_ufs_enabled=False,usb_activated=False,external_root_verified=False,host_only=True)


def evaluate():
    result=dict(ram=capacity(),board=usb_board(),usb=prelink_comparison())
    save(REPORT/'vermeer-root-options.json',result)
    print('Sparse lower bound',result['ram']['nonzero_page_bytes'],'input limit',result['ram']['packed_input_limit'])
    for key,v in result['usb']['variants'].items():
        print(key,v['kexts'],'kexts,',v['missing'],'missing,',v['stubbed'],'stubs, policy',v['policy_pass'])
    return result


def main():
    os.umask(0o077)
    if sys.argv[1:]==['--rebuild']:
        for tag,extras in CASES.items():
            if extras:
                build(native=NATIVE,reference=CLT_REF,tag=tag,extra_roots=extras,board_symbols=True)
    elif sys.argv[1:]:
        raise SystemExit('usage: root_options.py [--rebuild]')
    evaluate()


if __name__=='__main__':
    main()
