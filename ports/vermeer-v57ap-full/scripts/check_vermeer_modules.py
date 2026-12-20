"""Read-only vermeer module, CCI and supply cross-check. Never grants a power lease."""
from pathlib import Path
import sys,hashlib,json,struct
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tools'))
from vermeer_map import nodes
# slot: approved profile bytes, CCI, master, PHY, GPIOs, address, register width, ID, lanes
PROFILES=(
('ofilm_ovx8000_wide_i','18526a84264d89b060da8c4c6e1f5e434b76e190f7b796baae6dda569f8326f3',0,0,5,102,118,16,2,0x300a,0x5650,0x210),
('aac_ov16a1q_front','b781daa40990149c88d98721205f0b2ec514d1c97a422a7be6474857841e9444',2,0,4,100,120,16,2,0x300a,0x5616,0x3210),
('ofilm_imx355_ultra','0efca627158b3848a4f754e700c7af4b37e677dfc9e31e4f6903b3492a66f485',0,1,2,101,117,26,2,0x16,0x355,0x3210),
('ofilm_gc02m1_macro','272a0c0908a79b8363672e3beff0310a9cc07b1045e4b5b8dbc68b674609379a',1,0,3,103,119,55,1,0xf0,0x2e0,0))
OPS={0:'MCLK',1:'VANA',2:'VDIG',3:'VIO',4:'VAF',8:'RESET'}
def must(ok,detail):
    if not ok:raise ValueError(detail)
def data(b):
    return list(struct.unpack('>%dI'%(len(b)//4),b))
def profile(raw,index):
    name,sha,cci,master,phy,clk,rst,addr,aw,reg,chip,lane=PROFILES[index]
    must(hashlib.sha256(raw).hexdigest()==sha,'unreviewed ODM file')
    base,total=struct.unpack_from('<II',raw,0xb8)
    must(204<base<=base+total<=len(raw) and not (base-204)%60,'directory')
    table={}
    for off in range(204,base,60):
        k,label,_,_,_,pos,n=struct.unpack_from('<I32s5I',raw,off)
        must(pos+n<=total and k not in table,'symbol span')
        table[k]=(label.rstrip(b'\0'),raw[base+pos:base+pos+n])
    def sections(key):
        return [buf for _,(sym,buf) in sorted(table.items()) if sym==key and buf]
    must(table[2][0]==b'sensorDriverData' and struct.unpack_from('<6I',table[2][1],44)==(addr*2,aw,2,reg,chip,0xffffffff if index==2 else 0xffff),'ID and width')
    must(sections(b'laneAssign')==[struct.pack('<H',lane)],'lanes')
    # The EEPROM and focus actuator have independent tables with the
    # same label. Resolve only the two references inside sensorDriverData.
    def power(offset):
        count,ref=struct.unpack_from('<II',table[2][1],offset)
        field,buf=table[ref]
        must(field==b'powerSetting' and 0<count<=16 and len(buf)==count*12,'power table reference')
        return [[OPS[op],value,delay] for op,value,delay in struct.iter_unpack('<3I',buf)]
    up,down=power(22*4),power(24*4)
    must([v for op,v,delay in up if op=='MCLK']==[19200000] and
         [v for op,v,delay in up if op=='RESET']==[0,1] and
         sorted(op for op,v,_ in up if v)==sorted(op for op,v,_ in down if not v),'unbalanced power table')
    return dict(slot=index,source_sha=sha,name=name,cci=cci,master=master,phy=phy,mclk_gpio=clk,reset_gpio=rst,
                addr7=addr,id_reg=reg,id_address_bytes=aw,expected_word=chip,lane_map=lane,
                power_up=up,power_down=down,approved=False)
def board(path,folder):
    tree={k:n.properties for k,n in nodes(path).items()}
    refs={}
    for k,v in tree.items():
        ph=v.get('phandle')
        if ph:
            must(ph not in refs,'duplicate phandle')
            refs[ph]=k
    results=[]
    for i,record in enumerate(PROFILES):
        q=profile((folder/('com.qti.sensormodule.vermeer_'+record[0]+'.bin')).read_bytes(),i)
        k,=[k for k in tree if k.startswith('/soc/qcom,cci') and k.endswith('/qcom,cam-sensor'+str(i))]
        v=tree[k]
        must(k.startswith('/soc/qcom,cci%d@'%q['cci']) and data(v['cell-index'])==[i] and data(v['cci-master'])==[q['master']] and
             data(v['csiphy-sd-index'])==[q['phy']] and data(v['gpio-reset'])==[1] and
             data(v['gpios'])[1::3]==[q['mclk_gpio'],q['reset_gpio']],'FDT camera endpoint')
        names=v['regulator-names'].rstrip(b'\0').decode().split('\0')
        supplies={}
        for name,low,high in zip(names,data(v['rgltr-min-voltage']),data(v['rgltr-max-voltage']),strict=True):
            if name=='cam_clk':continue
            ph=v[name+'-supply'];n=refs[ph];props=tree[n]
            regulator=props['regulator-name'].rstrip(b'\0').decode()
            users=[(key,field,item.get('status',b'ok').rstrip(b'\0').decode()) for key,item in tree.items()
                   for field,x in item.items() if field.endswith('-supply') and x==ph]
            desc=dict(provider=regulator,request_uv=[low,high],peers=sorted(users))
            if regulator.startswith('fan53870-l'):
                channel=int(regulator[-1]);start=496000 if channel<=2 else 1504000
                code=(low-start+7999)//8000
                must(0<=code<=255 and 1<=channel<=7,'WL2868C code')
                desc.update(channel=channel,code=code,encoded_uv=start+code*8000,in_dt_range=low<=start+code*8000<=high)
            if regulator=='pm_humu_l8':
                must(tree[n.rsplit('/',1)[0]]['qcom,resource-name']==b'ldob8\0','L8B alias')
                desc['rpmh']='ldob8'
            if regulator=='camera_macro_iovdd_ldo':
                must(data(props['gpio'])[1:]==[66,0] and 'enable-active-high' in props,'macro VIO GPIO')
                desc['active_high_gpio']=66
            supplies[name]=desc
        must(all(('cam_'+op.lower()) in supplies for op,_,_ in q['power_up'] if op not in ('RESET','MCLK')),'missing supplier')
        q['supplies']=supplies
        results.append(q)
    return results
if __name__=='__main__':
    folder,a,b=map(Path,sys.argv[1:])
    digests=[hashlib.sha256(x.read_bytes()).hexdigest() for x in (a,b)]
    must(len(set(digests))==2,'two independent snapshots required')
    entries=board(a,folder)
    must(entries==board(b,folder),'board descriptors differ')
    print(json.dumps(dict(dtb=digests,modules=entries),indent=2))
