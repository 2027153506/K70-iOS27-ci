"""Stage this K70's verified block image as inert files. No raw device writes, mount or reboot."""
from contextlib import contextmanager
import io
import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path

from bridge import REPORT, PRIVATE, now, save, locked_main, target
from ksu_check import VERSION, PATCHED, check_history, load, sha
from mac_usb import open_device
from pi_probe import identify
from transport import current
from validate import ROOT, require, digest

SIZE = 16633561088
BAND = 128 << 20
PIN = 'b788ed29a7bf5d9659005e9de09ff378b8159406642c89d3b254f4a32d8ef1e8'
INDEX_PIN = '5c5ef05fd63cc0f8cc8aa91913a4304f8894409ef5a8f6af23a53bce4be37427'
MEDIA = ROOT/'build/vermeer-v57ap/root-lab/vermeer-readonly.blocks'
INDEX = REPORT/'migration-parts.json'
FOLDER = '/data/local/tmp/k70-vermeer-24A446-b788ed29a7bf'
LEDGER = PRIVATE/'migration/stage.json'
PUBLIC = REPORT/'migration-stage.json'


def validate_index(index):
    require(index['format']=='K70-read-only-blocks-v1' and index['product']=='vermeer'
            and index['os']=='iPhone18,3' and index['build']=='24A446' and index['bytes']==SIZE
            and index['sha256']==PIN and index['block_bytes']==4096 and index['segment_bytes']==BAND,
            'wrong volume set')
    require(len(index['parts'])==(SIZE+BAND-1)//BAND,'wrong band count')
    for i,part in enumerate(index['parts']):
        require(part['name']=='media-%03d.bin'%i and part['bytes']==min(BAND,SIZE-i*BAND)
                and re.fullmatch('[a-f0-9]{64}',part['sha256']),'invalid band descriptor')
    source=load(REPORT/'vermeer-root-medium.json')
    require(source['windows']==index['windows'] and source['image_sha256']==PIN and source['read_only']
            and source['real_primary_gpt_rejected'] and not source['android_partitions_used'],'wrong source')
    return index


@contextmanager
def session():
    expected=target()
    phone=current(expected)
    require(phone and phone.mode=='adb','K70 USB ADB not ready')
    dev,signer=open_device(phone)
    try:
        require(dev.connect(rsa_keys=[signer],transport_timeout_s=9,auth_timeout_s=15,read_timeout_s=18),'ADB not authorized')
        def raw(cmd,timeout=16):
            return dev._service(b'exec',cmd.encode(),transport_timeout_s=timeout,read_timeout_s=timeout,
                                timeout_s=timeout,decode=False)
        def run(args,timeout=16):
            require(len(args)==2 and args[0]=='shell','identity read only')
            return 0,raw(args[1],timeout),b''
        require(identify(run,phone.serial)=='MATCH' and current(expected)==phone,'USB target changed')
        def shell(cmd,timeout=16):
            output=raw('set -e; umask 077; '+cmd+'; echo K70_STAGE_OK',timeout)
            require(len(output)<16384 and output.endswith(b'K70_STAGE_OK\n'),
                    'K70 command incomplete: '+output.decode(errors='replace').replace(phone.serial,'[private]')[-250:])
            return output[:-13].decode().strip()
        props=shell('id -u; getprop ro.build.version.incremental; getprop ro.boot.slot_suffix; '
                    'getprop sys.boot_completed; getprop ro.adb.secure; getenforce; bootctl get-snapshot-merge-status; '
                    'sha256sum /dev/block/by-name/init_boot_b | cut -d" " -f1').splitlines()
        require(props==['0',VERSION,'_b','1','1','Enforcing','none',PATCHED],'different phone state')
        def push(blob,name):
            require(re.fullmatch(r'incoming-[0-9a-f]{16}',name) and len(blob)<=BAND,'invalid temporary name or size')
            require(current(expected)==phone,'changed USB identity')
            dev.push(io.BytesIO(blob),FOLDER+'/'+name,st_mode=stat.S_IFREG|0o600,transport_timeout_s=30,read_timeout_s=45)
        yield shell,push
        require(current(expected)==phone,'USB disconnected')
    except Exception as exc:
        if type(exc).__module__.startswith(('usb1','adb_shell')):
            raise RuntimeError('K70 USB transfer interrupted: '+type(exc).__name__) from None
        raise
    finally:
        dev.close()


def free_bytes(shell):
    kb=shell("df -k /data/local/tmp | awk 'NR==2 {print $4}'")
    require(kb.isdecimal(),'cannot read free space')
    return int(kb)*1024


def open_folder(shell):
    require(shell('readlink -f /data/local/tmp')=='/data/local/tmp','unexpected parent')
    if not LEDGER.exists():
        require(shell(f'if [ -L {FOLDER} ] || [ -e {FOLDER} ]; then echo occupied; else echo free; fi')=='free',
                'existing device directory is not ours')
        require(free_bytes(shell)>SIZE+(8<<30),'insufficient room for the verified images')
        token=secrets.token_hex(16)
        save(LEDGER,dict(token=token,folder=FOLDER,start=now(),manifest=sha(INDEX)))
        shell(f'mkdir -m 700 {FOLDER}; cd {FOLDER}; printf %s {token} > .owner; chmod 400 .owner; chown 2000:2000 .')
    meta=load(LEDGER)
    require(meta['folder']==FOLDER and meta['manifest']==sha(INDEX) and re.fullmatch('[a-f0-9]{32}',meta['token']),
            'unrecognized transfer record')
    prefix=(f'[ ! -L {FOLDER} ]; cd {FOLDER}; [ "$(pwd -P)" = "{FOLDER}" ]; '
            f'[ "$(stat -c %u:%a .)" = "2000:700" ]; [ ! -L .owner ]; [ "$(cat .owner)" = "{meta["token"]}" ]; ')
    shell(prefix+'test -f .owner')
    return meta,prefix


def publish(shell,push,prefix,name,blob,expected):
    require(re.fullmatch(r'(media-\d{3}\.bin|index\.json|volume-check-[0-9a-f]{12})',name)
            and digest(blob)==expected,'unverified local part')
    temporary='incoming-'+secrets.token_hex(8)
    present=shell(prefix+f'if [ -L {name} ]; then exit 12; elif [ -e {name} ]; then '
                  f'test -f {name}; sha256sum {name} | cut -d" " -f1; else echo absent; fi',35)
    if present!='absent':
        require(present==expected,'refusing to overwrite a different file')
        return False
    shell(prefix+f'test ! -e {temporary}; test ! -L {temporary}')
    push(blob,temporary)
    mode='500' if name.startswith('volume-check-') else '400'
    result=shell(prefix+f'test ! -L {temporary}; test -f {temporary}; '
                 f'test "$(stat -c %h:%s {temporary})" = "1:{len(blob)}"; '
                 f'test "$(sha256sum {temporary} | cut -d\" \" -f1)" = {expected}; '
                 f'chmod {mode} {temporary}; test ! -e {name}; test ! -L {name}; mv -n {temporary} {name}; '
                 f'test ! -e {temporary}; stat -c %a:%s {name}',65)
    require(result==mode+':'+str(len(blob)), 'unverified write')
    return True


def stage():
    check_history()
    require(sha(INDEX)==INDEX_PIN,'index has changed')
    obj=validate_index(load(INDEX))
    require(not MEDIA.is_symlink() and MEDIA.is_file() and MEDIA.stat().st_size==SIZE
            and not MEDIA.stat().st_mode & 0o222,'source changed')
    with session() as (shell,push), MEDIA.open('rb') as src:
        meta,prefix=open_folder(shell)
        progress=dict(start=meta['start'],folder=FOLDER,stage='UPLOADING',expected_bytes=SIZE,
                      source_sha256=PIN,verified_bytes=0,verified_parts=0,raw_partition_writes=0,
                      flash=False,booted=False,format=obj['format'],index_sha256=sha(INDEX))
        sent=0
        begin=time.monotonic()
        for i,part in enumerate(obj['parts']):
            if i%8==0:
                require(free_bytes(shell)>BAND+(8<<30),'free space changed')
                temperature=int(shell('cat /sys/class/power_supply/battery/temp'))
                require(temperature<430,'battery warm, stop staging and allow cooling')
            data=src.read(part['bytes'])
            require(len(data)==part['bytes'],'short media read')
            if publish(shell,push,prefix,part['name'],data,part['sha256']):
                sent+=len(data)
            progress.update(verified_parts=i+1,verified_bytes=src.tell(),time=now(),
                            verified_percent=round(src.tell()*100/SIZE,2))
            save(PUBLIC,progress)
            print(now(),'part',i+1,'of',len(obj['parts']),progress['verified_percent'],'%',
                  round(sent/2**20/(time.monotonic()-begin),2),'MiB/s',flush=True)
        require(src.tell()==SIZE and not src.read(1),'wrong input size')
        publish(shell,push,prefix,'index.json',INDEX.read_bytes(),meta['manifest'])
        shell(prefix+'sync',120)
        progress.update(time=now(),stage='BANDS_VERIFIED',free_after=free_bytes(shell))
        save(PUBLIC,progress)
        print('PASS each band and index verified on K70. Full volume check pending.')
    return 0


if __name__=='__main__':
    if sys.argv[1:]!=['--stage']:raise SystemExit('usage: migration_stage.py --stage')
    sys.exit(locked_main(stage))
