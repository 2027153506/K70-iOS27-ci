"""K70 sector-path test over immutable files. Does not run IOKit, UFS, APFS or iOS binaries."""
from pathlib import Path
import json
import os
import subprocess
import sys

from bridge import atomic, locked_main, now, save
from diagnostic_kernel import S
from iphone import BOARD, ROOT
from migration_guard import check_media, get
from migration_stage import (INDEX_PIN, LEDGER, MEDIA, REPORT, digest, load, open_folder, publish,
                             require, session, sha)
from verify_stage import LAB, PORT, inputs as base_inputs

SRC=PORT/'volume-read'
WORK=LAB/'volume-read'
VROOT=ROOT/'src/UniXNU/kits/VerifiedRoot'
PINS={
    'RootWindowRead.h':'e8d98556290cf540204227f863b043eb09996bb87d38e1d6894b83b351c8d112',
    'RootTransportLayout.h':'5f52df07f7db0c47feccd9234ddc2cfad0057c3ce54cc4e2746a01fb05f44d5c',
    'verified_root.c':'9f61a30277c28eec8d11b4ac088275389917894349bb18e2cf09f697eec1e1e3',
    'verified_root.h':'f2adaf66667c291123b850564a778db1618f96cd8d5b3c0122ac7d9c3882da9b',
}


def prepare():
    files=base_inputs()
    del files['main_test.go'],files['layout.bin']
    old=b'Encode(verify(m))'
    require(files['main.go'].count(old)==1 and digest(files['main.go'])==get('verifier')['inputs']['main.go'],
            'unexpected base file reader')
    files['main.go']=files['main.go'].replace(old,b'Encode(probe(m))')
    for name in ('reader.go','apfs.go','system.go','window.cpp'):
        files[name]=(SRC/name).read_bytes()
    for name,expected in PINS.items():
        if name.startswith('Root'):
            file=BOARD/'drivers/ShengUfs'/name
            require(sha(S/name)==expected,'source file changed in kernel build')
        else:
            file=VROOT/('src' if name.endswith('.c') else 'include')/name
        require(sha(file)==expected,'changed dependency '+name)
        files[name]=file.read_bytes()
    return files


def identity(files):
    return {k:digest(v) for k,v in files.items()}


def build(arch):
    files=prepare()
    path=WORK/arch
    require(not WORK.is_symlink() and not path.is_symlink() and path.resolve().parent.parent==LAB.resolve(),'output path')
    path.mkdir(parents=True,exist_ok=True)
    for name,blob in files.items():
        if name!='window.cpp':
            atomic(path/name,blob)
    env=dict(os.environ,GOOS=arch,GOARCH='arm64',GO111MODULE='off',CGO_ENABLED='1',GOWORK='off',
             GOTOOLCHAIN='local',GOPROXY='off',GOFLAGS='',CC='clang')
    cc=['clang']
    link='-s -w -buildid='
    if arch=='linux':
        cc=['zig','cc','-target','aarch64-linux-musl']
        env['CC']=' '.join(cc)
        link+=' -linkmode external -extldflags -static'
    subprocess.run([*cc,'-std=c++17','-x','c++','-fno-exceptions','-fno-rtti','-Wall','-Wextra',
                    '-Werror','-Wno-unused-function','-O2','-I.', '-c',SRC/'window.cpp','-o','window.syso'],
                    cwd=path,env=env,check=True)
    exe=path/'read-volumes'
    subprocess.run(['go','build','-trimpath','-buildvcs=false','-ldflags='+link,'-o',exe,'.'],
                   cwd=path,env=env,check=True)
    kind=subprocess.check_output(['file',exe],text=True)
    print(kind.strip(),flush=True)
    if arch=='linux':
        require('aarch64' in kind and 'statically linked' in kind,'not a static binary')
    save(REPORT/('migration-reader-'+arch+'.json'),dict(inputs=identity(files),sha256=sha(exe),arch=arch))


def query(arch,replay=False):
    require(not replay or arch=='darwin','replay must stay on the Mac')
    exe=WORK/arch/'read-volumes'
    proof=get('reader-'+arch)
    require(sha(exe)==proof['sha256'] and identity(prepare())==proof['inputs'],'rebuild before running')
    if arch=='darwin':
        result=json.loads(subprocess.check_output([exe,'--single'],cwd=MEDIA.parent,timeout=90))
    else:
        require(LEDGER.is_file(),'no record of K70 transfer')
        original=check_media('returned')
        require(get('reader-darwin')['inputs']==proof['inputs'] and get('seek-darwin')['binary']==get('reader-darwin')['sha256'],
                'run identical sources on the host first')
        with session() as (shell,push):
            _,prefix=open_folder(shell)
            marker=digest(shell('cat /proc/sys/kernel/random/boot_id').encode())
            require(marker==original['boot_id_sha256'],'phone has restarted since verification')
            pin=proof['sha256']
            fn='volume-check-'+pin[:12]
            require(publish(shell,push,prefix,fn,exe.read_bytes(),pin),'temporary filename occupied')
            guard=prefix+f'test ! -L {fn}; test "$(stat -c %h:%a {fn})" = "1:500"; '+\
                  f'test "$(sha256sum {fn} | cut -d" " -f1)" = "{pin}"; '
            try:
                result=json.loads(shell(guard+f'env -i GOMAXPROCS=2 ./{fn}',timeout=120))
            finally:
                shell(guard+f'rm ./{fn}; test ! -e {fn}')
            result.update(boot_id_sha256=marker,checker_removed=True)
        require(result['volumes']==get('seek-darwin')['volumes'],'K70 differs from host')
    require(result['goos']==arch and result['files']==(1 if arch=='darwin' else 124) and result['arch']=='arm64'
            and result['key_sha256']==get('host')['key_sha256'] and result['index_sha256']==INDEX_PIN,
            'incorrect input')
    require(set(result['volumes'])=={'OS','SystemOS'},'incomplete volume set')
    for name,v in result['volumes'].items():
        ref=get('host')['volumes'][name]
        require(v['negative_cases']==8 and v['apfs']['uuid']==ref['volume_uuid']
                and v['volume_sha256']==ref['sha256'] and v['verified_pages']>v['sector_requests']
                and v['transport_reads']>v['sector_requests'] and len(v['apfs']['directory_records'])==2,
                'missing authenticated reads or negative cases')
        print('PASS',name,v['apfs']['name'],v['apfs']['directory_records'],v['sector_requests'],'sector requests,',
              v['split_boundaries'],'file boundaries,',v['verified_pages'],'verified 4K page reads')
    result.update(time=now(),binary=proof['sha256'],dependencies=PINS,userspace='Android' if arch=='linux' else 'macOS',
                  controller_io=False,filesystem_mounted=False,apple_seal_verified=False,guest_executed=False)
    if replay:
        expected=get('seek-darwin')
        require(dict(result,time=expected['time'])==expected,'replay differs from the original result')
    else:
        save(REPORT/('migration-seek-'+arch+'.json'),result)
    return 0


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:]==['host']:
        build('darwin')
        query('darwin')
    elif sys.argv[1:]==['cross']:
        build('linux')
    elif sys.argv[1:]==['handset']:
        sys.exit(locked_main(lambda:query('linux')))
    elif sys.argv[1:]==['replay']:
        query('darwin',True)
    else:
        sys.exit('usage: volume_read.py host|cross|handset|replay')
