"""Offline audit of the recorded K70 transfers, temporary boots and Android readbacks."""
import sys
from datetime import datetime

from bridge import save
from migration_guard import (REPORT, SIZE, PIN, check_return, check_long_return, get, require, sha)
from volume_read import PINS, WORK, identity, prepare


def check_storage(prefix=''):
    storage=get(prefix+'storage')
    require(storage['crypto_state']=='encrypted' and storage['crypto_type']=='file'
            and storage['filesystem']=='f2fs' and not storage['unixnu_present']
            and storage['super_total_bytes']<SIZE==storage['android_file_bytes']
            and storage['largest_internal_or_end_gap_bytes']=={'sda':0,'sde':0}
            and storage['temporary_checker_files']==storage['incomplete_uploads']==0
            and not storage['native_volume_mounted'],'storage facts changed')
    modes=[line.split() for line in storage['media_modes_sizes']]
    require(sum(int(a) for a,b in modes)==124 and all(b.startswith('400:1:') for a,b in modes)
            and sum(int(a)*int(b.split(':')[-1]) for a,b in modes)==SIZE,'wrong file status or size')
    return dict(bytes=SIZE,sha256=PIN,folder=storage['folder'],files=124,raw_partition_writes=0,
                filesystem='Android F2FS',unixnu_partition=False,native_root_mounted=False)


def check_seeks():
    machine=get('seek-linux')
    host=get('seek-darwin')
    require(machine['volumes']==host['volumes'] and machine['files']==124 and host['files']==1
            and machine['checker_removed'] and machine['boot_id_sha256']==get('after')['boot_id_sha256']
            and machine['userspace']=='Android' and not machine['filesystem_mounted']
            and not machine['guest_executed'] and not machine['apple_seal_verified'],'unmatched file reads')
    materials=identity(prepare())
    for arch,result in (('linux',machine),('darwin',host)):
        build=get('reader-'+arch)
        require(build['inputs']==materials and result['dependencies']==PINS and
                result['binary']==build['sha256']==sha(WORK/arch/'read-volumes'),'reader provenance mismatch')
    images=machine['volumes']
    os=images['OS']['apfs']
    other=images['SystemOS']['apfs']
    for name in ('OS','SystemOS'):
        require(images[name]['apfs']['uuid']==get('returned')['volumes'][name]['volume_uuid']
                and images[name]['negative_cases']==8,'missing volume or negative case')
    require(os['name']=='Rave24A446.V57OS' and os['xid']==499 and
            other['name']=='Rave24A446.V57SystemCryptex' and other['xid']==16,'unexpected APFS metadata')
    files=os['inspected_files']
    require(files['product']=='iPhone OS' and files['system_version']=='27.0.1' and files['build']=='24A446'
            and not files['launchd_executed'] and files['launchd_arch']=='arm64e' and files['launchd_bytes']==639376
            and files['launchd_sha256']=='c640246d38aaeb2d2372aff1e5aa0de59dec267f53c0dfc155f7837e717af68b'
            and files['plist_sha256']=='c81b7b4ec009c2d51879f1151099531679bc9873d8108b59a61a860dc4c9ebc7',
            'unexpected release or boot file')
    sums={k:sum(entry[k] for entry in images.values()) for k in
          ('sector_requests','split_boundaries','verified_pages','negative_cases')}
    require(sums==dict(sector_requests=418,split_boundaries=122,verified_pages=730,negative_cases=16),
            'incomplete transport checks')
    return dict(platform='Android userspace',volume_names=[os['name'],other['name']],**files,**sums)


def trial(prefix,return_proof):
    watch=get(prefix+'restart')
    boot=get(prefix+'boot')
    health=get(prefix+'health')
    board=get(prefix+'board')
    after=get(prefix+'after')
    visual=get(prefix+'display')
    require(health['boot_completed'] and health['su_uid']==0 and health['slot']=='_b'
            and health['adb_auth'] and health['selinux']=='Enforcing' and health['stored_parts']==124
            and board['state']=='ANDROID_RETURN_VERIFIED' and board['unchanged_board_hardware']
            and board['reservations_checked']==65 and not board['changed_images']
            and board['matching_gpts']=={'sda':True,'sde':True}
            and board['baseline_changes_from_stock']==['init_boot_b']
            and after['time']<=health['time'] and board['time']>=after['time'],'Android return missing')
    require(visual['boot_image_sha256']==boot['sha256'] and visual['android_return_seen']
            and not visual['ios_userspace_started'],'visual evidence belongs to another boot')
    # A transfer success, Android restart or delay alone is not evidence that
    # the early kernel reached its framebuffer console.
    if visual['xnu_marker_seen'] is True:
        require(visual['guest_execution']=='console_seen' and boot['checkpoint'] in visual['observation'],
                'user did not identify the specific marker')
    else:
        require(visual['guest_execution']=='unconfirmed','unwitnessed checkpoint')
    def time(s):return datetime.fromisoformat(s)
    start=time(boot['transfer_end'])
    ready=time(watch[-1]['time'])
    uptime=int(watch[-1]['uptime'])
    return dict(transfer_at=boot['transfer_end'],checkpoint=boot['checkpoint'],image_bytes=boot['bytes'],
                fastboot_command_accepted=True,android_ready_at=watch[-1]['time'],
                observed_to_android_seconds=int((ready-start).total_seconds()),
                estimated_to_android_kernel_seconds=int((ready-start).total_seconds())-uptime,
                observation=visual['observation'],marker_seen=visual['xnu_marker_seen'],
                guest_execution=visual['guest_execution'],su_uid=health['su_uid'],
                **return_proof)


def verify():
    first=trial('',check_return())
    trials=[first]
    if (REPORT/'migration-45-boot.json').exists():
        trials.append(trial('45-',check_long_return()))
        require(check_storage('45-')==check_storage(),'post-trial media inventory changed')
    result=dict(media=check_storage(),sector_test=check_seeks(),trials=trials,
                verified_device_scans=len(trials)+1,verified_blocks_per_scan=4028928,
                booted_ios_userspace=False,installed_ios=False,android_slot='b',android_recovered=True,
                xnu_console_observed=any(t['marker_seen'] is True for t in trials))
    if len(trials)==2:
        result['timing_comparison']={
            'expected_checkpoint_delay_difference_seconds':33,
            'observed_android_ready_difference_seconds':trials[1]['observed_to_android_seconds']-first['observed_to_android_seconds'],
            'estimated_android_kernel_difference_seconds':trials[1]['estimated_to_android_kernel_seconds']-first['estimated_to_android_kernel_seconds'],
            'timing_alone_confirms_xnu':False}
    print('PASS on-device scans',result['verified_device_scans'],'of',SIZE,'bytes, owner signatures, IPSW digests')
    print('PASS OS file metadata and executable digest in Android, no guest code launched by reader')
    for t in trials:
        print('PASS return',t['checkpoint'],t['observed_to_android_seconds'],'s, unchanged boot images',
              t['unchanged_partition_hashes'],'XNU console evidence',t['guest_execution'])
    return result


if __name__=='__main__':
    if sys.argv[1:] not in ([],['--record']):
        sys.exit('usage: verify_migration.py [--record]')
    evidence=REPORT/'migration-acceptance.json'
    result=verify()
    if sys.argv[1:]==['--record']:
        require(not evidence.exists(),'do not overwrite sealed evidence')
        save(evidence,result)
    else:
        require(get('acceptance')==result,'recorded acceptance differs')
