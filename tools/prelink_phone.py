"""Prelink an isolated v57ap fileset on macOS. Unqualified results stay in the lab."""
import hashlib, json, os, shutil, struct, subprocess, sys, tempfile
from pathlib import Path
from iphone import ROOT, IOS, KIT, KIT_REV, POLICY, TREE, OUT, DECODED, PROFILE, PHONE, check_policies, decode
from validate import require, digest, revision
from bridge import save

def count_sites(by_owner):
    return sum(sum(loc.values()) for loc in by_owner.values())

def fileset_ids(path):
    with path.open('rb') as f:
        head=f.read(32)
        magic,cpu,sub,filetype,n,size,flags,reserved=struct.unpack('<8I',head)
        require(magic==0xfeedfacf and cpu==0x100000c and filetype==12 and 0<n<65536 and size<16<<20,'fileset header')
        cmds=f.read(size)
    pos=0; names=[]
    for i in range(n):
        tag,length=struct.unpack_from('<II',cmds,pos)
        require(length>=8 and pos+length<=size and length%8==0,'load command bounds')
        if tag==0x80000035:
            off=struct.unpack_from('<I',cmds,pos+24)[0]
            require(32<=off<length,'fileset id range')
            entry=cmds[pos+off:pos+length]
            require(b'\0' in entry,'unterminated fileset ID')
            names.append(entry.split(b'\0')[0].decode())
        pos+=length
    require(pos==size and len(names)==len(set(names)) and 'com.apple.kernel' in names,'invalid collection index')
    return names

def build(native=None,reference=None,tag='base',extra_roots=(),board_symbols=False):
    sys.path.insert(0,str(IOS/'scripts'))
    from unixnu.kernel import check_prelink_regressions
    from unixnu.util import Error
    decode();check_policies()
    spec=PROFILE['kernel']['prelink']
    require(revision(KIT)==KIT_REV,'different prelink kit')
    policy=json.loads((POLICY/'prelink-regression.json').read_text())
    original=fileset_ids(DECODED)
    roots=list(dict.fromkeys([*spec['roots'],*extra_roots]))
    require(set(roots)<=set(original),'missing donor root bundle')
    native=native or OUT/'kernel/kernel.macho'
    reference=reference or TREE/'build/xnu/fileset-reference/mach.release.bcm2837.unstripped.noctf'
    ref_meta=json.loads(reference.with_suffix('.json').read_text())
    ref_sha=digest(reference.read_bytes())
    require(ref_meta['inputs']['mode']=='lto' and ref_sha==ref_meta['sha256'],'LTO provenance')
    buf=native.read_bytes(); nh=digest(buf)
    require(struct.unpack_from('<I',buf,12)[0]==2 and struct.unpack_from('<I',buf,8)[0]&0xffffff==2,'expected arm64e native')
    if tag=='base':
        require(nh==json.loads((OUT/'kernel/kernel.json').read_text())['candidate_sha256'],'wrong native input')
    folder=ROOT/'build/iphone-prelink'/tag
    folder.mkdir(parents=True,exist_ok=True)
    final=folder/'kernel.experimental.macho'
    with tempfile.TemporaryDirectory(dir=folder,prefix='.run-') as t:
        stage=Path(t)
        kit=stage/'XnuPrelink'
        shutil.copytree(KIT,kit,ignore=shutil.ignore_patterns('.git','__pycache__'))
        fixture=IOS/spec['reviewed_fixture']
        copy=kit/'fixtures'/fixture.name
        shutil.copyfile(fixture,copy)
        require(json.loads(copy.read_text())['inputs']['kernelcache_sha256']==spec['kernelcache_sha256'],'wrong fixture donor')
        subprocess.run([sys.executable,IOS/spec['reviewed_fixture_check'],'--native',native,'--fixture',copy,
                        '--report',folder/'vnode-layout.json'],cwd=TREE,check=True)
        if board_symbols:
            from verify_symbols import verify
            board_fixture=verify(native,reference)
            shutil.copyfile(board_fixture,kit/'fixtures'/board_fixture.name)
        work=stage/final.name
        if final.with_suffix('.map.json').is_file():
            shutil.copyfile(final.with_suffix('.map.json'),work.with_suffix('.map.json'))
        args=[sys.executable,kit/'emit_prelink.py','--kernel',native,'--prelinked',DECODED,
              '--slide='+spec['slide'],'--fileset-reference',reference,'--output',work]
        for name in roots: args+=['--root',name]
        print('Matching',len(roots),'roots in',len(original),'fileset entries against',nh,flush=True)
        subprocess.run(args+spec['extra_args'],check=True,cwd=TREE)
        report=json.loads(work.with_suffix('.json').read_text())
        require(report['candidate_sha256']==digest(work.read_bytes()) and report['candidate_bytes']==work.stat().st_size,'wrong candidate')
        require(report.get('reference_sha256')==ref_sha,'wrong reference map')
        index=fileset_ids(work)
        require(set(roots)<=set(index) and set(index)<=set(original),'wrong dependency closure')
        gate=None
        try: check_prelink_regressions(report,policy)
        except Error as exc: gate=str(exc)
        report['map']=str(final.with_suffix('.map.json'))
        report['output']=str(final)
        layout=json.loads((folder/'vnode-layout.json').read_text())
        require(layout['native_sha256']==nh,'wrong ABI report')
        checks={k:dict(verified=sum(v=='verified' for v in layout[k].values()),total=len(layout[k])) for k in ('descriptors','objects')}
        summary=dict(board='vermeer',product=PROFILE['ipsw']['product'],profile=PHONE,
            native_sha256=nh,kit=KIT_REV,release_lto_sha256=ref_sha,fixture_sha256=digest(copy.read_bytes()),
            kernelcache_sha256=spec['kernelcache_sha256'],donor_entries=len(original),roots=len(roots),
            retained_entries=len(index),retained_kexts=len(index)-1,checks=checks,format=report['format'],
            sha256=report['candidate_sha256'],size=report['candidate_bytes'],candidate=str(final.relative_to(ROOT)),
            missing=count_sites(report['missing']),stubbed=count_sites(report['stubbed']),
            policy_pass=gate is None,policy_failure=gate,policy_source='UniXNU-fuxi/'+spec['regression_policy'],
            boot_verified=False,allow_boot=False,allow_flash=False)
        for p in (work,work.with_suffix('.map.json')):
            os.replace(p,folder/p.name)
        if board_symbols:
            pair=json.loads(final.with_suffix('.map.json').read_text())
            for entry in json.loads(board_fixture.read_text())['functions']:
                actual=pair['functions'][entry['original']]
                require(actual['name']==entry['native_symbol'] and actual['how']=='reviewed','incorrect binding')
            summary['board_fixture_sha256']=digest(board_fixture.read_bytes())
        save(final.with_suffix('.json'),report)
        save(ROOT/'reports'/('iphone-prelink-'+tag+'.json'),summary)
        print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary
if __name__=='__main__':
    os.umask(0o077)
    build()
