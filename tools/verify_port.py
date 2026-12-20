"""Cross-check the one-time physical trial and all offline products without opening USB."""
import json,re,os,tempfile,sys,subprocess
from pathlib import Path
from vermeer_map import (ROOT,SRC,REPORT,HANDSET,STOCK,FD,HW,FDT,LAB,FW,PKG,TREE,MEM,sha,save,load,nodes,require,inputs)
from vermeer_menu import (OUT as MENU,inspect_fd,verify_image,bootimg,SimpleNamespace)
from vermeer_payload import VOLUME
from iphone import IOS,PROFILE,POLICY,KIT,DECODED,check_policies
from verify_symbols import verify,CLT_REF
from diagnostic_kernel import NATIVE,DEV,STAGE
from verify_stock import FOLDER,VERSION
from verify_storage import audit_fileset
from prelink_phone import fileset_ids,count_sites
from bridge import now
from unixnu.kernel import check_prelink_regressions
from unixnu.util import sha256_file
from vermeer_input import OBJ, D as INPUT
from root_medium import FILE
from verify_volumes import identity,COMPONENTS
from handoff import CODE
from boot_snapshot import ALLOWED
from verify_console import verify as verify_console
from vermeer_spi import LIB as SPI_ARCHIVE
from ksu_check import check_local as ksu_local, check_history as ksu_history
from root_options import evaluate as check_storage_routes
def record(name):return load(REPORT/(name+'.json'))
def check_device():
    before=record('vermeer-runtime'); after=record('vermeer-return')
    trial=record('vermeer-boot-trial')
    require(before['time']<trial['begin']<=trial['fastboot_query_at']<trial['transfer_end']<after['time'],'trial chronology')
    require(before['uid']==after['uid']==0 and before['android']==after['android'] and
            after['android']['sys.boot_completed']=='1' and before['uptime_seconds']>after['uptime_seconds'] and
            after['state']=='ANDROID_RETURN_VERIFIED','no actual post-boot Android evidence')
    require(before['route']==after['route']=='MAC_USB_ADB' and before['unchanged_image_count']==after['unchanged_image_count']==len(ALLOWED)
            and not after['changed_images'] and after['matching_gpts']=={'sda':True,'sde':True},'unstable storage')
    snap=record('boot-snapshot')
    require(load(FOLDER/'progress.json')==load(FOLDER/'manifest.json')==snap and snap['state']=='SNAPSHOT_VERIFIED'
            and not snap['phone_writes'] and not snap['user_files_copied'] and set(snap['images'])==set(ALLOWED),'backup record')
    a,b=nodes(HANDSET/'live.dtb'),nodes(HANDSET/'after-menu.dtb')
    for k in a:
        if k.startswith('/hypervisor/') or k in ('/chosen','/memory'):continue
        require(a[k].properties==b[k].properties,'physical property changed '+k)
    require(a['/memory'].cells('reg')==b['/memory'].cells('reg') and after['reservations_checked']==65,'RAM change')
    v=trial['getvar'];fb=record('fastboot-board')
    require(v['product']=='vermeer' and v['unlocked']==fb['boot']=='yes' and v['current-slot']=='b' and
            v['slot-successful:b']=='yes' and v['slot-unbootable:b']=='no' and v['is-userspace']=='no','bootloader state')
    for k in ['boot_a','boot_b','dtbo_a','dtbo_b','userdata']:
        require(int(v['partition-size:'+k],0)==snap['layout'][k]['bytes'],'fastboot/GPT '+k)
    require(trial['device_transfer_attempts']==1 and not trial['flash'] and not trial['change_slot'] and
            not trial['partition_writes'] and not trial['ramdisk_bytes'] and not trial['xnu_sent'] and not trial['ios_sent']
            and trial['command_accepted'] and trial['fastboot_exit']==0 and trial['fastboot_log'].count('OKAY')==2,'wrong trial scope')
    require(trial['device_display_verified'] and trial['display_evidence'] and
            [r['mode'] for r in trial['usb_observations']][0]=='disconnected' and trial['usb_observations'][-1]['mode']=='adb',
            'missing physical observation or return')
    return dict(bootloader_unlocked=True,observed_uefi_display=trial['display_evidence'],temporary_boot_time=trial['transfer_end'],
          android_verified_at=after['time'],android_version=VERSION,slot='b',unchanged_images=len(ALLOWED),
          verified_backup_bytes=sum(ALLOWED.values()),same_android_gpts=True,flash=False,ios_device_boot=False)
def check_menu():
    trial=record('vermeer-boot-trial')
    report=record('vermeer-menu')
    require(sha(MENU)==report['sha256']==trial['menu_sha256']=='0d1a4a87b14b9b0878f8559f753a159335fb0cf56c1b9a0e1dcf2824a0fd8018','different menu')
    require(report['hardware_tested'] and not report['contains_ios'] and not report['contains_xnu'],'mislabelled payload')
    result=verify_image(MENU.read_bytes(),FD.read_bytes(),FDT.read_bytes())
    require(all(report[k]==v for k,v in result.items()),'container drift')
    parts,mem=inspect_fd(FD.read_bytes())
    require(parts==report['embedded_modules'] and mem==report['descriptor_table_sha256'],'firmware drift')
    require(record('vermeer-firmware')['fd_sha256']==sha(FD) and sha(FW/MEM)==record('vermeer-uefi-memory')['firmware_map_sha256']
            and sha(HW)==record('vermeer-board')['xnu_dtb_sha256'],'DT or module provenance')
    require(sha(LAB/'firmware.patch')==record('vermeer-firmware')['patch'],'missing firmware delta')
    var=list((FD.parents[1]/'AARCH64/MdeModulePkg/Universal/Variable/RuntimeDxe').glob('**/AutoGen.h'))
    require(any(re.search(r'#define _PCD_VALUE_PcdEmuVariableNvModeEnable\s+1U',x.read_text()) for x in var),'no emulated UEFI variable evidence')
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        other=Path(tmp)/MENU.name
        ctx=SimpleNamespace(board={'firmware':{'config':'vermeer'}},tree=TREE,work=LAB)
        bootimg.build(ctx,FW,FD,FDT,output=other)
        require(sha(other)==sha(MENU),'cannot reproduce the menu image')
    return dict(menu_sha256=sha(MENU),fd_sha256=sha(FD),firmware_modules_checked=len(parts),ramdisk_bytes=0)
def check_kernel():
    check_policies()
    summary=record('iphone-prelink-diagnostic');native=record('vermeer-native');fat=record('vermeer-payload')
    full=ROOT/summary['candidate'];raw=load(full.with_suffix('.json'))
    require(sha(NATIVE)==summary['native_sha256']==native['kernel_sha256'] and
            sha(full)==summary['sha256']==raw['candidate_sha256']==fat['members']['EFI/UniXNU/Payloads/kernel.macho']['sha256'],'kernel lineage')
    require(sha(DECODED)==PROFILE['kernel']['prelink']['kernelcache_sha256'] and
            sha(verify(NATIVE,CLT_REF))==summary['board_fixture_sha256'] and sha(CLT_REF)==summary['release_lto_sha256'],'reference provenance')
    require(set(fileset_ids(full))<=set(fileset_ids(DECODED)) and len(fileset_ids(full))==36,'dependency closure')
    check_prelink_regressions(raw,load(POLICY/'prelink-regression.json'))
    require(count_sites(raw['missing'])==summary['missing'] and count_sites(raw['stubbed'])==summary['stubbed'] and
            summary['policy_pass'] and not summary['allow_boot'] and not summary['allow_flash'],'unreviewed entry')
    gate=audit_fileset(full.read_bytes(),native)
    require(gate['returns_false_before_io'],'storage mode')
    for file in ['goodix_9916r.c','goodix_9916r.h']:
        require(sha(DEV/'drivers/VermeerInput'/file)==sha(INPUT/file),'decoder input changed')
    sensor=record('vermeer-goodix')
    require(sha(OBJ)==sensor['arm64e_sha256'] and sensor['asan'] and sensor['ubsan'],'touch build')
    spi=record('vermeer-spi')
    require(spi['arm64e_archive_sha256']==sha(SPI_ARCHIVE) and spi['spi_model'] and not spi['connected_hardware']
            and not spi['linked_reader_in_xnu'] and spi['real_touch_frames']==0 and
            spi['sources']['goodix_9916r.c']==sensor['source_sha256'] and
            all(spi['sources'][f]==sha(INPUT/f) for f in ['reader_9916r.c','reader_9916r.h','test_reader_9916r.c']),
            'SPI experiment changed')
    loader=record('vermeer-loader')
    console=verify_console()
    require(loader['driver_sha256']==sha(CODE/'DarwinBoot.c')==fat['darwinboot_sha256'] and
        loader['fat_sha256']==sha(VOLUME)==fat['fat_sha256'] and not loader['guest_instructions_executed'] and
        not fat['can_select_xnu'] and not fat['allow_device_transfer'],'loader or FAT drift')
    return dict(product=summary['product'],prelinked_sha256=sha(full),kext_count=summary['retained_kexts'],
        missing_sites=summary['missing'],stub_sites=summary['stubbed'],physical_ufs_enabled=False,
        guest_kernel_executed=False,host_only=True,loader_rejected_cases=loader['negative_inputs'],
        boot_abi_fields=console['abi_fields'],text_console_calls_checked=True,xnu_log_observed=False,
        goodix_abi_linked=True,spi_model_tested=True,live_spi_tested=False,spi_reader_linked_in_kernel=False)
def check_volumes():
    blocks=0
    for name,comp in COMPONENTS.items():
        r=record('vermeer-root-'+name)
        require(r['real_c_signature_and_block_verification'] and r['decrypted_dmg_sha384_matches_buildmanifest_digest'] and
                r['buildmanifest_sha384']==identity()[comp]['Digest'].hex() and r['image_sha256']==PROFILE['root'][name.lower()+'_image_sha256']
                and r['volume_uuid']==PROFILE['root'][name.lower()+'_volume_uuid'] and
                sha256_file(ROOT/r['table_file'])==r['table_sha256'],'unverified '+name)
        blocks+=r['blocks_verified']
    root=record('vermeer-root-medium')
    require(root['bytes']==FILE.stat().st_size and root['host_only'] and root['read_only'] and not root['android_partitions_used']
            and root['real_primary_gpt_rejected'] and root['partition_content_reads']==0 and
            root['parsed_windows']==root['parsed_objects']==2,'wrong root fixture')
    options=check_storage_routes()
    return dict(verified_volumes=2,verified_blocks=blocks,medium_bytes=root['bytes'],medium_sha256=root['image_sha256'],
            android_root_storage_available=False,sparse_ramdisk_fits=options['ram']['fits_sparse_input'],
            nonzero_page_bytes=options['ram']['nonzero_page_bytes'],usb_root_verified=False,
            prelink_regression_checks={k:v['policy_pass'] for k,v in options['usb']['variants'].items()})
def main():
    os.umask(0o077)
    final=dict(at=now(),handset=check_device(),menu=check_menu(),iphone=check_kernel(),volumes=check_volumes())
    if (REPORT/'ksu-acceptance.json').exists():
        ksu_local()
        final['later_ksu_maintenance']=ksu_history()
        print('PASS separate KernelSU maintenance, init_boot_b only, new boot ID and su UID 0')
    save(REPORT/'vermeer-acceptance.json',final)
    print('PASS earlier K70 menu trial and return to HyperOS, 14 unchanged boot partitions, two unchanged GPTs')
    print('PASS boot_args ABI and text console call sequence in both K70 kernels, host checks only')
    print('PASS verified blocks',final['volumes']['verified_blocks'],'earlier menu-only baseline, no kernel in that trial')
if __name__=='__main__':main()
