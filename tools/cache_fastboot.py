"""Prepare an arm64-only Debian cache. The Pi verifies InRelease before extraction."""
import hashlib, json, lzma, pathlib, subprocess, concurrent.futures
base=pathlib.Path(__file__).resolve().parents[1]/"cache/pi"
archive=base/"Packages.xz"
digest=hashlib.sha256(archive.read_bytes()).hexdigest()
if not any(s.split()==[digest,str(archive.stat().st_size),'main/binary-arm64/Packages.xz'] for s in (base/'InRelease').read_text().splitlines()):
    raise SystemExit("Index hash mismatch")
want={'fastboot','android-libbase','android-liblog','android-libcutils','android-libziparchive','android-libsparse','android-libboringssl','libprotobuf32t64','libusb-1.0-0','libbsd0','libmd0','zlib1g'}
entries={}
for block in lzma.open(archive,'rt').read().split('\n\n'):
    if block.split('\n',1)[0].split(': ',1)[-1] not in want: continue
    d=dict(s.split(': ',1) for s in block.splitlines() if ': ' in s and not s.startswith(' '))
    if d['Architecture']!='arm64' or not d['Filename'].startswith('pool/main/'): raise ValueError('unexpected package')
    entries[d['Package']]={k:d[k] for k in ('Filename','SHA256','Version','Size')}
if set(entries)!=want: raise RuntimeError(want-set(entries))
def fetch(name):
    item=entries[name]
    file=base/(name+'.deb')
    if not file.exists() or hashlib.sha256(file.read_bytes()).hexdigest()!=item['SHA256']:
        subprocess.run(['curl','-fsSL','--proto','=https','--max-time','65','--retry','4','--retry-all-errors','--connect-timeout','9','https://deb.debian.org/debian/'+item['Filename'],'-o',str(file)],check=True)
    if hashlib.sha256(file.read_bytes()).hexdigest()!=item['SHA256']: raise ValueError(name)
    print(name,item['Version'],item['Size'],flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    list(pool.map(fetch,sorted(entries)))
(base/'packages.json').write_text(json.dumps(entries,indent=2,sort_keys=True)+'\n')
