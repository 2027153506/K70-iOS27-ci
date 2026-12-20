"""Verify K70 payload bytes, block tables, owner signatures and IPSW digests, never mount them."""
import json
import os
import subprocess
import sys

from bridge import atomic, locked_main, now, save
from iphone import POLICY, check_policies
from migration_stage import (FOLDER, INDEX, INDEX_PIN, LEDGER, MEDIA, PIN, PUBLIC, REPORT, SIZE, digest, load,
                             open_folder, publish, require, session, sha, validate_index, free_bytes)
from vermeer_map import LAB, PORT

SRC = PORT/'volume-check'
WORK = LAB/'volume-check'
BUILD = REPORT/'migration-verifier.json'
HOST = REPORT/'migration-host.json'
NAMES = ('OS','SystemOS')


def inputs():
    check_policies()
    require(sha(INDEX)==INDEX_PIN, 'wrong index')
    validate_index(load(INDEX))
    key=(POLICY/'OS/trusted-key.bin').read_bytes()
    require((POLICY/'SystemOS/trusted-key.bin').read_bytes()==key, 'public key mismatch')
    with MEDIA.open('rb') as f:
        result={'index.json':INDEX.read_bytes(),'layout.bin':f.read(4096),'public.bin':key,
                'main.go':(SRC/'main.go').read_bytes(),'main_test.go':(SRC/'main_test.go').read_bytes()}
    for name in NAMES:
        result[name+'.header']=(POLICY/name/'manifest.header.bin').read_bytes()
    return result


def build():
    require(not WORK.is_symlink() and WORK.resolve().parent==LAB.resolve(),'unsafe build output')
    WORK.mkdir(exist_ok=True)
    material=inputs()
    for name,data in material.items():
        atomic(WORK/name,data)
    env=dict(os.environ,GOARCH='arm64',CGO_ENABLED='0',GOWORK='off',GOPROXY='off',GOTOOLCHAIN='local')
    subprocess.run(['go','test','-v','-count=1','main.go','main_test.go'],cwd=WORK,env=env,check=True)
    records={}
    for platform in ['darwin','linux']:
        path=WORK/('check-'+platform)
        subprocess.run(['go','build','-trimpath','-buildvcs=false','-ldflags=-s -w -buildid=',
                        '-o',path,'main.go'],cwd=WORK,env=dict(env,GOOS=platform),check=True)
        records[platform]=sha(path)
        print(subprocess.check_output(['file',path],text=True).strip())
    require((WORK/'check-linux').read_bytes()[:6]==b'\x7fELF\x02\x01','expected static ELF')
    save(BUILD,dict(compiled=records,inputs={k:digest(v) for k,v in material.items()}))


def validate_result(result,platform):
    require(result['sha256']==PIN and result['bytes']==SIZE and result['files']==(124 if platform=='linux' else 1)
            and result['goos']==platform and result['arch']=='arm64' and set(result['volumes'])==set(NAMES),
            'failed whole image verification')
    for name in NAMES:
        item=result['volumes'][name]
        ref=load(REPORT/('vermeer-root-'+name+'.json'))
        require(item['blocks']==ref['blocks_verified'] and item['sha256']==ref['image_sha256'] and
                item['sha384']==ref['buildmanifest_sha384'] and item['verified_root_signature'] is True and
                item['table_sha256']==ref['table_sha256'] and item['signed_header_sha256']==ref['header_sha256']
                and item['volume_uuid']==ref['volume_uuid'].replace('-','').lower()
                and result['key_sha256']==ref['trusted_key_sha256'] and ref['full_raw_sha384_matches_buildmanifest_digest'],
                'volume verification failed: '+name)
    return sum(v['blocks'] for v in result['volumes'].values())


def verify(phase):
    platform='darwin' if phase=='host' else 'linux'
    path=WORK/('check-'+platform)
    records=load(BUILD)
    require(sha(path)==records['compiled'][platform] and
            records['inputs']=={k:digest(v) for k,v in inputs().items()},'rebuild the verified checker')
    start=now()
    print(start,phase,'reading complete image',flush=True)
    if phase=='host':
        result=json.loads(subprocess.check_output([path,'--single'],cwd=MEDIA.parent,timeout=420))
        dest=HOST
    else:
        require(phase in ('handset','returned','45-returned'),'invalid phone phase')
        stage=load(PUBLIC)
        require(LEDGER.is_file() and stage['stage']=='BANDS_VERIFIED' and stage['verified_bytes']==SIZE and
                stage['verified_parts']==124 and stage['index_sha256']==INDEX_PIN and stage['source_sha256']==PIN
                and stage['folder']==FOLDER and not stage['flash'],'incomplete transfer')
        host=load(HOST)
        validate_result(host,'darwin')
        dest=REPORT/('migration-'+phase+'.json')
        with session() as (shell,push):
            _,prefix=open_folder(shell)
            if phase!='handset':
                record=REPORT/('migration-45-after.json' if phase=='45-returned' else 'migration-after.json')
                require(digest(shell('cat /proc/sys/kernel/random/boot_id').encode())==load(record)['boot_id_sha256'],
                        'different startup from post-trial check')
            binary=path.read_bytes()
            fingerprint=digest(binary)
            checker='volume-check-'+fingerprint[:12]
            publish(shell,push,prefix,checker,binary,fingerprint)
            guard=prefix+f'test ! -L {checker}; test "$(stat -c %h:%a {checker})" = "1:500"; '+\
                  f'test "$(sha256sum {checker} | cut -d" " -f1)" = "{fingerprint}"; '
            try:
                result=json.loads(shell(guard+f'env -i GOMAXPROCS=2 ./{checker}',timeout=420))
            finally:
                shell(guard+f'rm ./{checker}; test ! -e {checker}')
            require(result['volumes']==host['volumes'],'host and K70 verification results differ')
            result.update(device='vermeer',path=FOLDER,free_bytes=free_bytes(shell),
                          checker_removed=True,boot_id_sha256=digest(shell('cat /proc/sys/kernel/random/boot_id').encode()))
    blocks=validate_result(result,platform)
    result.update(start=start,finish=now(),blocks=blocks,checker_sha256=sha(path),matches_buildmanifest=True,
                  signature_source='UniXNU VerifiedRoot owner policy',mounted=False,boot_evidence=False)
    save(dest,result)
    print('PASS',phase,result['files'],'files,',result['bytes'],'bytes,',blocks,
          'blocks, two VerifiedRoot signatures and two IPSW SHA-384 digests in',round(result['seconds'],2),'seconds')
    return 0


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:]==['build']:
        build()
    elif sys.argv[1:]==['host']:
        verify('host')
    elif sys.argv[1:] in (['handset'],['returned'],['45-returned']):
        sys.exit(locked_main(lambda: verify(sys.argv[1])))
    else:
        sys.exit('usage: verify_stage.py build|host|handset|returned|45-returned')
