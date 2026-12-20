"""Construct an offline-only K70/v57ap FAT with no kernel action. Verify all files on read-back."""
from pathlib import Path
import copy,os,shutil,sys,subprocess,struct,tempfile,tomllib,re
from vermeer_map import (ROOT,LAB,REPORT,HW,WINDOW,TREE,sha,save,require,load,atomic,digest,HANDSET,PORT)
from iphone import PROFILE,IOS,CACHE,POLICY,check_policies
from unixnu.devicetree import generate
from unixnu.payload import write_volume
import handoff
from verify_storage import audit_fileset
BASE=LAB/'payload'
VOLUME=BASE/'vermeer-cn-offline.fat'
SPEC=PORT/'offline-menu.toml'
MIB=1<<20
MACHO='EFI/UniXNU/Payloads/kernel.macho'
CONFIG='EFI/UniXNU/unixnu.toml'
def parse_adt(b):
    entries={}
    def parse(at,parent,depth):
        require(depth<=32 and at+8<=len(b),'invalid ADT subtree')
        size,n=struct.unpack_from('<II',b,at);at+=8
        require(0<size<=256 and n<=256,'ADT node size')
        props={}
        for _ in range(size):
            require(at+36<=len(b),'truncated ADT')
            tag,count=struct.unpack_from('<32sI',b,at);at+=36
            key=tag.rstrip(b'\0').decode()
            require(key and tag==key.encode().ljust(32,b'\0') and len(key)<32 and key not in props and
                    at+count<=len(b),'malformed ADT property')
            props[key]=b[at:at+count]
            at+=(count+3)&~3
        name=props['name'].rstrip(b'\0').decode()
        require(name and '/' not in name and props['name']==name.encode()+b'\0','node name')
        path=parent+'/'+name
        require(path not in entries,'duplicate ADT node')
        entries[path]=props
        for _ in range(n):at=parse(at,path,depth+1)
        return at
    require(parse(0,'',0)==len(b),'ADT trailing bytes')
    return {k.removeprefix('/device-tree'):v for k,v in entries.items()}
def validate_adt(b):
    d=parse_adt(b)
    require(d['']['model']==b'iPhone18,3\0' and d['']['target-sub-type']==b'V57AP\0' and
            d['']['compatible'].split(b'\0')[:5]==[b'V57AP',b'iPhone18,3',b'AppleARM',b'xiaomi,vermeer',b'qcom,sm8550'],'wrong ADT')
    ch=d['/chosen']
    read=lambda p,k:int.from_bytes(d[p][k],'little')
    require((read('/chosen','dram-base'),read('/chosen','dram-size'))==WINDOW and
            read('/chosen','darwinboot-memory-size')==handoff.WINDOW_SIZE,'memory')
    require(PROFILE['root']['os_volume_uuid'].encode() in ch['root-matching'] and 'unique-chip-id' not in ch and
            'text-fixups' not in ch and read('/chosen','amfi-only-platform-code')==1 and len(ch['random-seed'])==256,'chosen')
    require(d['/chosen/memory-map']=={'name':b'memory-map\0','RootPolicies':bytes(16),'TrustCache':bytes(16)},'memory map')
    require([k for k in d if k.startswith('/arm-io/')]==['/arm-io/intc'] and d['/psci']['method']==b'smc\0','hardware not isolated')
    base=struct.unpack('<QQQ',d['/arm-io']['ranges'])[1]
    reg=struct.unpack('<QQQQ',d['/arm-io/intc']['reg'])
    require((base+reg[0],reg[1],base+reg[2],reg[3])==(0x17100000,0x10000,0x17180000,0x200000)
            and read('/arm-io/intc','redistributor-stride')==0x40000,'interrupt controller')
    cpu={'d46':'a510','d4d':'a715','d47':'a710','d4e':'x3'}
    raw=load(HANDSET/'hw-extra.json')['values']
    ids={int(i):format((int(v,16)>>4)&0xfff,'x') for i,v in re.findall(r'MIDR (\d) (0x[0-9a-f]+)',raw)}
    require(len(ids)==8 and len([k for k in d if k.startswith('/cpus/')])==8,'CPU count')
    for i in range(8):
        name='/cpus/cpu'+str(i)
        require(read(name,'reg')==i<<8 and read(name,'timebase-frequency')==19200000 and
                d[name]['compatible']==('arm,cortex-'+cpu[ids[i]]+'\0').encode() and
                read(name,'cluster-type')==ord('E' if i<3 else 'P'),'CPU affinity or core model')
    return {'adt_nodes':len(d),'cpu_models':[cpu[ids[i]] for i in range(8)],'mpidr_matched':True,'gicv3_matched':True}
def check_config(config):
    c=tomllib.loads(config.decode())
    require(set(c)=={'version','boot','kits','entry'} and c['version']==1 and c['kits']=={'autoload':False} and
            c['boot']=={'default':'reset','timeout':-1,'fallback_timeout':30},'unsafe config')
    require([e['action'] for e in c['entry']]==['reset','shutdown'] and all(e['id']==e['action'] and
            e['type']=='action' and set(e)=={'id','type','action','title'} for e in c['entry']),'unexpected boot action')
def trust_bundle(scratch):
    originals=[CACHE/n for n in ['043-70219-666.dmg.aea.trustcache','043-69319-711.dmg.aea.trustcache']]
    require(all(sha(f)==PROFILE['ipsw']['sha256'][f.name] for f in originals),'trust pin')
    target=scratch/'static.trustcache'
    subprocess.run([sys.executable,IOS/'scripts/bundle-ipsw-trust.py',target,*originals],check=True)
    b=target.read_bytes();info=load(scratch/'static.trustcache.json')
    count,a,z=struct.unpack_from('<III',b)
    require(count==2 and a==12 and info['bundle_sha256']==digest(b) and not info['modified'] and
        [digest(b[a:z]),digest(b[z:])]==info['modules_sha256'],'static bundle')
    return b,info['entries']
def policies():
    p=(TREE/'build/sheng-source-storage/root-policies.bin').read_bytes()
    require(len(p)==1152 and struct.unpack_from('<8s7Q',p)==(b'VROOTB01',1,2,1152,64,544,608,544),'policy header')
    for i,name in enumerate(['OS','SystemOS']):
        require(p[64+i*544:608+i*544]==(POLICY/name/'manifest.header.bin').read_bytes(),'signed policy '+name)
    return p
def assemble_adt():
    cfg=copy.deepcopy(PROFILE)
    cfg['payload']['adt']['owned_memory_size']=hex(handoff.WINDOW_SIZE)
    require(sha(HW)==load(REPORT/'vermeer-board.json')['xnu_dtb_sha256'],'DTB changed')
    data=generate(HW,cfg,trust=True,root_policies=True,data=False)
    validate_adt(data)
    return data
def check_artifacts(files,ref):
    require(set(files)=={CONFIG,MACHO,MACHO+'.adt',MACHO+'.vroot',MACHO+'.trustcache'},'FAT content')
    check_config(files[CONFIG])
    require(digest(files[MACHO])==ref['sha256'] and ref['policy_pass'] and ref['format']=='MH_FILESET' and not ref['allow_boot'],'prelink')
    require(files[MACHO+'.vroot']==policies(),'changed policy bundle')
    audit_fileset(files[MACHO],load(REPORT/'vermeer-native.json'))
    report=validate_adt(files[MACHO+'.adt'])
    report.update(handoff.verify(files[MACHO],files[MACHO+'.adt'],files[MACHO+'.trustcache'],files[MACHO+'.vroot']))
    return report
def readback(volume):
    require(volume.is_file() and volume.stat().st_size==96*MIB,'FAT size')
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        subprocess.run(['mcopy','-i',volume,'-s','-Q','::*',folder+'/'],check=True,capture_output=True)
        return {str(p.relative_to(folder)):p.read_bytes() for p in Path(folder).rglob('*') if p.is_file()}
def main(recheck=False):
    os.umask(0o077)
    check_policies()
    BASE.mkdir(parents=True,exist_ok=True)
    ref=load(REPORT/'iphone-prelink-diagnostic.json')
    native=load(REPORT/'vermeer-native.json')
    require(native['kernel_sha256']==ref['native_sha256'] and native['storage_start']['returns_false_before_io'] and
            not native['controller_enabled'],'hardware storage entry')
    with tempfile.TemporaryDirectory(dir=BASE) as work:
        src=Path(work)
        trust,entries=trust_bundle(src)
        if not recheck:
            files={CONFIG:SPEC.read_bytes(),MACHO:(ROOT/ref['candidate']).read_bytes(),MACHO+'.adt':assemble_adt(),
                   MACHO+'.vroot':policies(),MACHO+'.trustcache':trust}
            check_artifacts(files,ref)
            stage=src/'staging'
            for name,data in files.items():atomic(stage/name,data)
            for p in stage.rglob('*'):os.utime(p,(1704067200,1704067200))
            temp=src/'offline.fat'
            write_volume(stage,temp,'K70LAB',96)
            require(readback(temp)==files,'FAT readback differs')
            temp.replace(VOLUME)
        extracted=readback(VOLUME)
        require(extracted[MACHO+'.trustcache']==trust and extracted[CONFIG]==SPEC.read_bytes(),'different config or trust')
        result=check_artifacts(extracted,ref)
        result.update(fat_bytes=VOLUME.stat().st_size,fat_sha256=sha(VOLUME),trust_entries=entries,
            members={k:{'bytes':len(v),'sha256':digest(v)} for k,v in sorted(extracted.items())},
            path=str(VOLUME.relative_to(ROOT)),unique_chip_id_included=False,entry_actions=['reset','shutdown'],
            can_select_xnu=False,boot_verified=False,allow_flash=False,allow_device_transfer=False)
        if recheck:require(result==load(REPORT/'vermeer-payload.json'),'payload no longer matches report')
        else:save(REPORT/'vermeer-payload.json',result)
        print('PASS FAT readback,',entries,'trust entries,',result['segments'],'segments,',result['map_orderings'],'memory map permutations,',result['bootstrap_bytes'],'bytes used')
if __name__=='__main__':main(sys.argv[1:]==['--verify'])
