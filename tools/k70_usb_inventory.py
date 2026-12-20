"""Verify current transport from the actual FAT payload. Never pair, install or reset."""
from pathlib import Path
import sys,re,subprocess,hashlib,json
def parse_usb(config):
    if len(config)<9 or config[:2]!=bytes((9,2)) or len(config)!=int.from_bytes(config[2:4],'little'):raise ValueError('bad config')
    i=0;entries={};used=set();item=None
    while i<len(config):
        n,kind=config[i:i+2]
        if n<2 or i+n>len(config):raise ValueError('bad descriptor')
        d=config[i:i+n];i+=n
        if kind==4:
            if n!=9 or d[2] in entries or d[3]:raise ValueError('unknown interface or alternate')
            entries[d[2]]=item=dict(kind=list(d[5:8]),num=d[4],eps=[])
        if kind==5:
            if not item or n!=7 or d[2] in used or (d[2]&15)==0:raise ValueError('endpoint conflict')
            used.add(d[2]);item['eps'].append([hex(d[2]),d[3]&3,int.from_bytes(d[4:6],'little')])
    if len(entries)!=config[4] or any(len(x['eps'])!=x['num'] for x in entries.values()):raise ValueError('truncated endpoints')
    return entries
def main(path):
    build=json.loads(Path(path).read_bytes())
    fat=Path(build['fat_file'])
    assert hashlib.sha256(fat.read_bytes()).hexdigest()==build['fat_sha256']
    def payload(name):
        k='EFI/UniXNU/Payloads/'+name
        b=subprocess.check_output(['mcopy','-i',fat,'::/'+k,'-'])
        assert hashlib.sha256(b).hexdigest()==build['members'][k]
        return b
    b=payload('kernel.macho')
    header=Path('ports/vermeer-v57ap-day/k70_usb_protocol.h').read_text()
    array=header.split('k70_usb_config[67] = {',1)[1].split('}',1)[0]
    config=bytes(int(v.strip(),0) for v in array.strip().split(','))
    print(build['variant'],'kernel config occurrences',b.count(config))
    print('interfaces',parse_usb(config))
    if config not in b:raise SystemExit('descriptor not confirmed in prelink')
    assert b'K70DBG004' in b
    print('CDC endpoint indices in DWC3',sorted((int(ep,0)&15)*2+(int(ep,0)>>7) for i in parse_usb(config).values() for ep,k,m in i['eps']))
    print('unavailable: no additional management interface in this configuration')
    try:parse_usb(config.replace(b'\x07\x05\x81\x02',b'\x07\x05\x01\x02'))
    except ValueError:print('duplicate endpoint rejected')
    else:raise AssertionError('conflict was accepted')
if __name__=='__main__':main(sys.argv[1])
