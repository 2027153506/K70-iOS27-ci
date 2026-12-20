"""Isolated vermeer/iPhone configuration check. No boot or storage policy is carried over."""
from validate import ROOT,SRC,PHONE,OS,load,digest,require
from pathlib import Path
import json,os,shutil,subprocess,sys
os.umask(0o077)
lab=ROOT/'build/iphone-config'
driver=lab/'driver'
device=lab/'vermeer'
base=SRC/'UniXNU'
ref=SRC/'UniXNU-vermeer'
osroot=SRC/'UniXNU-ios/profiles/os'/PHONE
for p in (driver/'profiles/os',driver/'scripts',device):
    p.mkdir(parents=True,exist_ok=True)
def link(to,orig):
    require(orig.exists(),str(orig))
    if to.is_symlink() and to.resolve()==orig.resolve():return
    to.symlink_to(orig)
for name in ('components.toml','feeds.toml','drivers','kits','patches','package','profiles/arch'):
    link(driver/name,base/name)
shutil.copytree(base/'scripts/unixnu',driver/'scripts/unixnu',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
shutil.copy2(base/'unixnu',driver/'unixnu')
shutil.copytree(osroot,driver/'profiles/os'/PHONE,dirs_exist_ok=True)
for path in ('configs','drivers','dts','patches','feeds.toml'):
    link(device/path,ref/path)
for line in (osroot/'patches/xnu/series').read_text().splitlines():
    if line.startswith('arch:'):
        p=line.split('arch:',1)[1]
        require(digest((base/'profiles/arch/arm64e'/p).read_bytes())==digest((SRC/'UniXNU-ios/profiles/arch/arm64e'/p).read_bytes()),'iOS patch differs: '+p)
b=load(ref/'board.toml')
b['board']['os_profile']=PHONE
b['kernel'].pop('prelink')
b['kernel']['config_fragments']=[x.replace('os:configs/ipados.config','os:configs/ios.config') for x in b['kernel']['config_fragments']]
out=['# Host-only K70 configuration. No storage layout or phone payload supplied.','schema_version = 2']
for table in ['board','components','kernel','device_tree']:
    out+=['','['+table+']']+[key+' = '+json.dumps(val) for key,val in b[table].items()]
out+=['','[os_overrides.'+json.dumps(PHONE)+']','remove = ["userdata", "payload"]']
out+=['','[package]','unixnu = "../driver"','[package.defconfig]',json.dumps(PHONE)+' = "vermeer_defconfig"']
(device/'board.toml').write_text('\n'.join(out)+'\n')
args=['-D',str(device),'--os',PHONE,'--out',str(lab/'out'),'--local-module','soc:sm8550='+str(SRC/'UniXNU-sm8550-common')]
def run(a,path):
    r=subprocess.run([sys.executable,str(driver/'unixnu'),*a,*args],capture_output=True)
    path.write_bytes(r.stdout+r.stderr if r.returncode else r.stdout)
    if r.returncode:sys.exit((r.stderr or r.stdout).decode(errors='replace')[-450:])
    return r.stdout.decode()
log=run(['release','--no-deps','--check'],ROOT/'logs/iphone-config.log')
status=json.loads(run(['status','--json'],ROOT/'reports/iphone-profile.json'))
require(status['name']=='vermeer' and status['board']['ipsw']['product']=='iPhone18,3','Combination resolved to an incorrect target')
require(not any(k in status['board'] for k in ('userdata','bootimg','firmware','payload')),'Unexpected storage/boot configuration')
patches=[s.split(' ',3)[-1] for s in log.splitlines() if s.startswith('== patch ')]
reference=base/'out/vermeer'/OS/'vermeer'
a=[digest(Path(p).read_bytes()) for p in (reference/'xnu-patches.list').read_text().splitlines()]
b=[digest(Path(p).read_bytes()) for p in patches]
defconfig=(Path(status['output'])/'.config').read_bytes()
original=(reference/'.config').read_bytes()
sys.path.insert(0,str(base/'scripts'))
from unixnu.config import parse_config
resolved=parse_config(defconfig.decode())
reference_values=parse_config(original.decode())
differ=[k for k in sorted(set(resolved)|set(reference_values)) if resolved.get(k)!=reference_values.get(k)]
report={'effective_config_equal':not differ,'effective_differences':differ,'option_count':len(resolved),'board':status['name'],'phone':status['board']['ipsw']['product'],'ios':status['board']['ipsw']['version'],
        'patch_count':len(b),'ordered_patch_hashes_equal':a==b,'config_bytes_equal':original==defconfig,
        'reference_config_sha256':digest(original),'phone_config_sha256':digest(defconfig),'host_only':True}
(ROOT/'reports/iphone-preflight.json').write_text(json.dumps(report,indent=2)+'\n')
print(log.splitlines()[-1],json.dumps(report,ensure_ascii=False))
