"""Verify the two collected hardware FDTs. This is a layout check, not a DMA lease."""
import subprocess,hashlib,json,sys
from pathlib import Path
def check(path):
    def get(node,prop,typ='x'):
        out=subprocess.check_output(['fdtget','-t',typ,str(path),'/soc/'+node,prop],text=True).split()
        return out if typ=='s' else [int(v,16) for v in out]
    def expect(field,expected):
        if field!=expected:raise ValueError('camera board layout mismatch')
    for node,compat,base,size,spi in (
        ('qcom,csiphy2@ace8000','qcom,csiphy-v2.1.2',0xace8000,0x2000,0x1df),
        ('qcom,csid0@acb7000','qcom,csid780',0xacb7000,0xd00,0x259),
        ('qcom,ife0@ac62000','qcom,vfe780',0xac62000,0xf000,0x25a)):
        expect(get(node,'compatible','s')[0],compat)
        expect(get(node,'reg')[:2],[base,size])
        expect(get(node,'interrupts'),[0,spi,1])
    h='qcom,cam_smmu/msm_cam_smmu_ife'
    expect(get('qcom,cam_smmu','expanded_memory'),[])
    expect(get(h,'dma-coherent'),[])
    iommu=get(h,'iommus')
    if not iommu[0]:raise ValueError('missing iommu')
    expect(iommu[1:],[0x800,0x20])
    region=h+'/iova-mem-map/iova-mem-region-io'
    expect(get(region,'iova-region-start'),[0,0x100000])
    expect(get(region,'iova-region-len'),[0xf,0xffe00000])
    return dict(fdt_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),expanded=True,
        sid=iommu[1],mask=iommu[2],begin=0x100000,end_exclusive=0xffff00000,
        csiphy2=0xace8000,csid0=0xacb7000,ife0=0xac62000,mapped=None)
if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit('need two FDTs')
    rows=[check(Path(p)) for p in sys.argv[1:]]
    if rows[0]==rows[1]:raise SystemExit('duplicate FDT')
    print(json.dumps(rows,indent=2))
