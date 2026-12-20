"""Offline only. Verify snapshot scoping and measured arm64e compiler choices."""
import json, shutil, sys, tempfile
from pathlib import Path
pkg=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(pkg/'scripts'))
import k70_camera_size as sizing

def rejected(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('invalid option accepted')

def main():
    report=Path(sys.argv[1])
    expected=json.loads(report.read_bytes())
    assert len(expected)==128 and all(r['exports'] for r in expected)
    for d in (0, -1, 88001, True, '57000'):
        rejected(lambda:sizing.plan(report,d))
    root=pkg/'scripts/build_k70_ath12k_wifi.py'
    assert sizing.sha(root)==sizing.SCRIPT
    with tempfile.TemporaryDirectory() as tmp:
        temp=Path(tmp)
        bad=temp/'other.json'
        bad.write_bytes(report.read_bytes()+b' ')
        rejected(lambda:sizing.plan(bad,60000))
        s=temp/'src-r2-20261216-1149-cm170000-k3'
        (s/'scripts').mkdir(parents=True)
        cp=s/'scripts'/root.name
        shutil.copyfile(root,cp)
        patch=temp/'size.patch'
        rejected(lambda:sizing.stage(pkg,patch,report,60000))
        rejected(lambda:sizing.stage(s,s/'size.patch',report,60000))
        assert not patch.exists()
        alias=s.parent/'src-r2-20261216-1149-cm170001-k3'
        alias.symlink_to(s)
        rejected(lambda:sizing.stage(alias,patch,report,60000))
        before=sizing.sha(cp)
        result=sizing.stage(s,patch,report,60000)
        assert before==sizing.SCRIPT and result['script']!=before
        assert result['measured']>=60000 and sizing.sha(root)==before
        rejected(lambda:sizing.stage(s,patch,report,60000))
        rejected(lambda:sizing.stage(s,temp/'again.patch',report,60000))
        print(len(result['selected']),result['measured'],'bytes, snapshot only, original unchanged')
    if len(sys.argv)>2:
        old=Path(sys.argv[2]);base=old/'raw'
        for r in expected:
            assert sizing.sha(base/(r['name']+'.o'))==r['before']
            assert sizing.sha(report.parent/(r['name']+'.o'))==r['after']
        rejected(lambda:sizing.verify(old,report,60000))
        print('128 old and new objects checked. Unmodified build rejected for the reduced-size profile.')
if __name__=='__main__':main()
