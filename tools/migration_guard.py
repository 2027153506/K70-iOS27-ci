"""Read-only gates and chronology for the K70 split-media and temporary console experiment."""
from bridge import REPORT
from ksu_check import PATCHED, VERSION, baseline, check_history, load, require, sha, FOLDER
from migration_stage import SIZE, INDEX, INDEX_PIN, PIN, LEDGER, PUBLIC, validate_index
from ram_trial import IMAGE, EVIDENCE, FAT
from migration_kernel import profile
from verify_stage import HOST, BUILD, validate_result


def get(name):
    return load(REPORT/('migration-'+name+'.json'))


def check_phone(status):
    a=status['android']
    require(status['route']=='MAC_USB_ADB' and status['state']=='KSU_READ' and status['verified']
            and status['uid']==0 and status['selinux']=='Enforcing' and status['merge_state']=='none'
            and status['su_version']=='3.3.1:KernelSU' and status['version_code']==32680
            and status['daemon_matches_apk'] and status['manager_matches_release']
            and status['gpt_matches']=={'sda':True,'sde':True} and status['changed_from_stock']==['init_boot_b']
            and status['hashes']['init_boot_b']==PATCHED
            and status['hashes']==baseline(load(FOLDER/'manifest.json')),'phone differs from KSU baseline')
    require(a['ro.product.device']=='vermeer' and a['ro.product.model']=='23113RKC6C'
            and a['ro.build.version.incremental']==VERSION and a['ro.boot.slot_suffix']=='_b'
            and a['ro.boot.vbmeta.device_state']=='unlocked' and a['ro.boot.flash.locked']=='0'
            and a['ro.adb.secure']=='1' and a['ro.debuggable']=='0' and a['sys.boot_completed']=='1',
            'unexpected phone state')


def check_media(name):
    stage=load(PUBLIC)
    host=load(HOST)
    phone=get(name)
    validate_index(load(INDEX))
    require(sha(INDEX)==INDEX_PIN==load(LEDGER)['manifest']==stage['index_sha256']
            and stage['source_sha256']==PIN and stage['verified_bytes']==SIZE and stage['verified_parts']==124
            and stage['stage']=='BANDS_VERIFIED' and stage['raw_partition_writes']==0 and not stage['flash']
            and phone['path']==stage['folder']==load(LEDGER)['folder'] and stage['time']<=phone['start']
            and phone['start']<phone['finish'] and phone['checker_removed'] and phone['device']=='vermeer'
            and not phone['mounted'] and not phone['boot_evidence'] and phone['matches_buildmanifest']
            and phone['checker_sha256']==load(BUILD)['compiled']['linux']
            and host['checker_sha256']==load(BUILD)['compiled']['darwin']
            and validate_result(phone,'linux')==validate_result(host,'darwin')==4028928
            and phone['volumes']==host['volumes'],'split payload failed validation')
    return phone


def check_before():
    check_history()
    before=get('before')
    media=check_media('handset')
    check_phone(before)
    require(before['boot_id_sha256']==media['boot_id_sha256'] and media['finish']<=before['time']
            and before['battery_percent']>=40,'phone changed after verification')
    ram=load(EVIDENCE)
    require(not IMAGE.is_symlink() and not FAT.is_symlink() and not IMAGE.stat().st_mode&0o222
            and sha(IMAGE)==ram['sha256'] and sha(FAT)==ram['fat_sha256']
            and IMAGE.stat().st_size==ram['bytes']==102526976 and not ram['allow_flash']
            and not ram['internal_storage_enabled'] and not ram['userspace_supported']
            and not ram['system_volumes_attached'] and ram['marker']=='K70-C12'
            and ram['checkpoint']['fileset']['no_return'] and ram['checkpoint']['fileset']['psci_system_reset']
            and ram['loader']['negative_inputs']==11 and ram['loader']['abi_fields']==18,
            'diagnostic image changed')
    return before,ram


def check_fastboot(data,length):
    ref=load(REPORT/'ksu-transition.json')['getvar']
    for key,expected in {'product':'vermeer','is-userspace':'no','current-slot':'b','unlocked':'yes',
            'secure':'yes','slot-successful:b':'yes','slot-unbootable:b':'no','battery-soc-ok':'yes'}.items():
        require(data.get(key)==ref[key]==expected,'Fastboot gate: '+key)
    for key in ['partition-size:init_boot_b','partition-size:boot_b','partition-size:userdata','max-download-size']:
        require(int(data.get(key,'0'),0)==int(ref[key],0),'board geometry changed: '+key)
    require(0<length<=int(data['max-download-size'],0),'USB download limit')


def check_return():
    before,ram=check_before()
    boot=get('boot')
    check_fastboot(boot['getvar'],ram['bytes'])
    after=get('after')
    watch=get('restart')
    check_phone(after)
    require(boot['sha256']==ram['sha256'] and boot['partition_writes']==0 and not boot['flash']
            and not boot['change_slot'] and boot['attempts']==1 and boot['command_accepted']
            and boot['fastboot_exit']==0 and boot['fastboot_log'].count('OKAY')==2
            and 'Writing' not in boot['fastboot_log'] and 'Booting' in boot['fastboot_log'],
            'incomplete direct boot evidence')
    require(before['time']<=boot['begin']<=boot['fastboot_detected']<=boot['transfer_begin']
            <=boot['transfer_end']<=watch[-1]['time']<=after['time'] and
            watch[-1]['state']=='ANDROID_BOOTED' and watch[-1]['new_boot']
            and before['boot_id_sha256']!=after['boot_id_sha256'] and before['hashes']==after['hashes']
            and before['android']==after['android'],'return to original Android not confirmed')
    media=check_media('returned')
    require(media['start']>=watch[-1]['time'] and media['boot_id_sha256']==after['boot_id_sha256']
            and media['sha256']==get('handset')['sha256'],'post-restart content mismatch')
    return {'boot_id_changed':True,'slot':'b','android':VERSION,'version':after['su_version'],
            'unchanged_partition_hashes':len(after['hashes']),'unchanged_gpts':list(after['gpt_matches']),
            'unchanged_on_device_media_bytes':media['bytes'],'verified_blocks':media['blocks'],
            'verified_root_signatures':2,'ipsw_sha384_matches':2,'android_boot_completed':True}


LONG=profile(45)
LONG_IMAGE=LONG.area/'trial'/IMAGE.name
LONG_FAT=LONG.area/'trial'/FAT.name


def check_long_image():
    first=load(EVIDENCE)
    ram=load(LONG.evidence)
    for key in ('menu_baseline_sha256','kernel_args','ramdisk_bytes','segments','window_bytes','trust_entries',
                'map_orderings','darwinboot_sha256','cpu_models','menu_title'):
        require(ram[key]==first[key],'long trial changed '+key)
    for k,v in first['members'].items():
        if not k.endswith(('.macho','.adt')):
            require(ram['members'].get(k)==v,'unexpected firmware or policy change')
    require(not LONG_IMAGE.is_symlink() and not LONG_FAT.is_symlink() and not LONG_IMAGE.stat().st_mode&0o222
            and LONG_IMAGE.stat().st_size==ram['bytes']==first['bytes'] and ram['sha256']!=first['sha256']
            and ram['sha256']==sha(LONG_IMAGE) and ram['fat_sha256']==sha(LONG_FAT)
            and ram['marker']=='K70-T45' and ram['identity_checked'] and not ram['allow_flash']
            and not ram['internal_storage_enabled'] and not ram['system_volumes_attached']
            and not ram['userspace_supported'] and ram['loader']['negative_inputs']==11
            and ram['loader']['abi_fields']==18,'unexpected second trial image')
    for proof in ram['checkpoint'].values():
        require(proof['no_return'] and proof['interval_seconds']==45 and proof['psci_system_reset']
                and proof['counter_reads']==3,'unexpected second checkpoint')
    return ram


def check_long_before():
    check_return()
    original=get('after')
    before=get('45-before')
    check_phone(before)
    require(before['battery_percent']>=40 and before['time']>=get('seek-linux')['time']
            and all(original[k]==before[k] for k in ('android','hashes','boot_id_sha256','gpt_matches')),
            'different baseline for second trial')
    return before,check_long_image()


def check_long_return():
    before,ram=check_long_before()
    boot=get('45-boot')
    check_fastboot(boot['getvar'],ram['bytes'])
    after=get('45-after')
    watch=get('45-restart')
    check_phone(after)
    require(boot['sha256']==ram['sha256'] and boot['checkpoint']=='K70-T45' and boot['partition_writes']==0
            and not boot['flash'] and not boot['change_slot'] and boot['attempts']==1 and boot['command_accepted']
            and boot['fastboot_exit']==0 and boot['fastboot_log'].count('OKAY')==2
            and 'Writing' not in boot['fastboot_log'] and 'Booting' in boot['fastboot_log'],
            'missing second trial evidence')
    require(before['time']<=boot['begin']<=boot['fastboot_detected']<=boot['transfer_begin']
            <=boot['transfer_end']<=watch[-1]['time']<=after['time'] and watch[-1]['state']=='ANDROID_BOOTED'
            and watch[-1]['new_boot'] and before['boot_id_sha256']!=after['boot_id_sha256']
            and before['hashes']==after['hashes'] and before['android']==after['android'],'second return invalid')
    media=check_media('45-returned')
    require(media['start']>=watch[-1]['time'] and media['boot_id_sha256']==after['boot_id_sha256']
            and media['sha256']==get('handset')['sha256'],'second readback mismatch')
    return {'slot':'b','boot_id_changed':True,'unchanged_partition_hashes':len(after['hashes']),
            'unchanged_gpts':list(after['gpt_matches']),'verified_blocks':media['blocks'],
            'unchanged_on_device_media_bytes':media['bytes'],'android_boot_completed':True}
