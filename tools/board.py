"""Extract only the hardware facts needed for the K70 comparison. Never apply them."""
from pathlib import Path
import json,hashlib,subprocess,struct,tomllib
from validate import ROOT, require, OS,PHONE,load,digest

def query(dt,path,key,fmt='s'):
    r=subprocess.run(['/opt/homebrew/bin/fdtget','-t',fmt,str(dt),path,key],capture_output=True,text=True,timeout=4)
    if r.returncode or len(r.stdout)>12000:return None
    return r.stdout.strip()
def board(dt,reference=False):
    raw=dt.read_bytes()
    require(len(raw)>=40 and len(raw)<=4194304 and raw[:4]==bytes.fromhex('d00dfeed') and struct.unpack('>I',raw[4:8])[0]==len(raw),'invalid FDT')
    model=query(dt,'/','model')
    require(model and ('vermeer' in model.lower() or 'redmi k70' in model.lower()),'unexpected board name in DT')
    soc='/soc/qcom,qupv3_1_geni_se@ac0000'
    def mem(path):
        v=query(dt,path,'reg','x')
        return v.split() if v else []
    gmu=mem('/soc/qcom,gmu@3d69000') or mem('/soc/gmu@3d6a000')
    return dict(sha256=digest(raw),source='project' if reference else 'handset',model=model,
        gmu=gmu,ufs=mem('/soc/ufshc@1d84000'),
        se4spi=query(dt,soc+'/spi@a90000','status'),
        se4i2c=query(dt,soc+'/i2c@a90000','status'),
        touch_spi=query(dt,soc+'/spi@a90000/goodix@0','compatible'),
        touch_i2c=query(dt,soc+'/i2c@a90000/goodix-berlin@5d','compatible'),
        memory=mem('/memory') or mem('/memory@8c0000000'))
def compare(live=None):
    base=ROOT/'src/UniXNU-vermeer'
    hw=board(base/'firmware/dtb/vermeer.dtb',True)
    xnu=board(ROOT/'build/dt/vermeer.dtb',True)
    phone=load(ROOT/'src/UniXNU-ios/profiles/os'/PHONE/'profile.toml')
    pad=load(ROOT/'src/UniXNU/profiles/os'/OS/'profile.toml')
    hwdata=load(base/'board.toml')['userdata']
    report={'target':{k:phone['ipsw'][k] for k in ('version','build','product','device_class')},
         'upstream':{k:pad['ipsw'][k] for k in ('version','build','product','device_class')},
         'stock_reference':hw, 'xnu_reference':xnu, 'handset':None,
         'same_xnu_revision':phone['os']['xnu_revision']==pad['os']['xnu_revision'],
         'reference_userdata_bytes':(hwdata['last_lba']-hwdata['first_lba']+1)*hwdata['lba_bytes'],
         'issue':['host-only, board storage and touch require independent confirmation',
                  'GMU ranges differ between reference DTB and shared SM8550 DTSI',
                  'no automatic storage writes or boot operations']}
    if live:
        actual=board(live)
        report['handset']=actual
        report['changed_from_reference']=[k for k in ('se4spi','se4i2c','touch_spi','touch_i2c','gmu','ufs','memory') if hw[k]!=actual[k]]
    return report
if __name__=='__main__':
    (ROOT/'reports/board-reference.json').write_text(json.dumps(compare(),indent=2)+'\n')
    print('Checked vermeer stock FDT, compiled DTS and both 24A446 profiles.')
