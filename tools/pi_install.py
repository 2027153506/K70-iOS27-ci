"""Install the verified Debian arm64 fastboot bundle in the Pi user's private directory."""
import hashlib,json,lzma,os,platform,subprocess,shutil,sys,tempfile
from pathlib import Path
os.umask(0o077)
home=Path.home()
if platform.system()!='Linux' or platform.machine() not in ('aarch64','arm64') or b'Raspberry Pi 4 Model B' not in Path('/proc/device-tree/model').read_bytes():
    raise SystemExit('Pi 4 arm64 required')
if os.geteuid()==0: raise SystemExit('Use the unprivileged Pi account')
root=home/'.local/opt/k70-ios27'
root.mkdir(parents=True,exist_ok=True)
wanted={'fastboot','android-libbase','android-libboringssl','android-libcutils','android-liblog','android-libsparse','android-libziparchive','libbsd0','libmd0','libprotobuf32t64','libusb-1.0-0','zlib1g'}
keyring='/usr/share/keyrings/debian-archive-keyring.gpg'
if shutil.which('gpgv'):
    subprocess.run(['gpgv','--keyring',keyring,'InRelease'],check=True,stdout=subprocess.DEVNULL)
elif shutil.which('sqv'):
    subprocess.run(['sqv','--keyring',keyring,'--cleartext','InRelease'],check=True,stdout=subprocess.DEVNULL)
else:raise SystemExit('No Debian repository verifier available')
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
index=Path('Packages.xz')
if not any(l.split()==[sha_index,str(index.stat().st_size),'main/binary-arm64/Packages.xz'] for sha_index in [sha(index)] for l in Path('InRelease').read_text().splitlines()):
    raise SystemExit('arm64 index digest mismatch')
expected=json.loads(Path('packages.json').read_text())
if set(expected)!=wanted:raise SystemExit('Unexpected package set')
def records():
    record={}
    with lzma.open(index,'rt') as f:
        for l in f:
            if not l.strip():
                if record.get('Package') in wanted: yield record
                record={}
            elif l[:1]!=' ' and ': ' in l:
                k,v=l.rstrip('\n').split(': ',1)
                if k in ('Package','Architecture','Version','SHA256','Size','Filename'):record[k]=v
        if record.get('Package') in wanted: yield record
packages={p['Package']:p for p in records()}
if set(packages)!=wanted:raise SystemExit('Package missing')
for name,p in packages.items():
    file=Path(name+'.deb')
    if p['Architecture']!='arm64' or not p['Filename'].startswith('pool/main/') or p['SHA256']!=expected[name]['SHA256'] or sha(file)!=p['SHA256'] or file.stat().st_size!=int(p['Size']):
        raise SystemExit('Package verification failed: '+name)
with tempfile.TemporaryDirectory(dir=root) as td:
    t=Path(td)
    for name in sorted(wanted):
        subprocess.run(['dpkg-deb','--extract',name+'.deb',str(t)],check=True)
    wrapper=t/'fastboot'
    wrapper.write_text('''#!/bin/sh
set -eu
d="$(CDPATH="" cd -- "$(dirname -- "$0")" && pwd -P)/usr/lib"
export LD_LIBRARY_PATH="$d/aarch64-linux-gnu/android:$d/aarch64-linux-gnu"
exec "$d/android-sdk/platform-tools/fastboot" "$@"
''')
    wrapper.chmod(0o700)
    result=subprocess.run([str(wrapper),'--version'],check=True,capture_output=True,text=True)
    if '34.0.5' not in result.stdout:raise SystemExit('Unexpected fastboot version')
    revision=root/('fastboot-'+sha('packages.json')[:16])
    if not revision.exists(): t.rename(revision)
    link=root/('next-'+str(os.getpid()))
    link.symlink_to(revision.name)
    os.replace(link,root/'current')
print(result.stdout.splitlines()[0])
