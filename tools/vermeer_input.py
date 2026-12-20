"""Check private Goodix inputs, run instrumented tests, build the freestanding arm64e decoder."""
import re, os, subprocess, struct
from vermeer_map import ROOT, SRC, ASSETS, REPORT, load, sha, save, require, inputs, PORT
from iphone import revision
D=PORT.parent/'vermeer-v57ap-input'
B=ROOT/'build/vermeer-v57ap-input'
G=SRC/'goodix-vermeer'
OBJ=B/'goodix_9916r.arm64e.o'
CLT='/Library/Developer/CommandLineTools'
def layout():
    require(revision(G)=='d92dbc093c08af885d8a808a170a715c1c024312','Goodix protocol source changed')
    source=G/'qcom/opensource/touch-drivers/goodix_berlin_driver_9916'
    header=(source/'goodix_ts_core.h').read_text()
    require('xiaomi,vermeer-spi' in (source/'goodix_brl_spi.c').read_text(),'protocol mismatch')
    structs={}
    for name,expected in [('goodix_ic_info_misc',122),('goodix_ic_info_other',20),('goodix_ic_info_feature',10),
                          ('goodix_ic_info_version',16),('goodix_fw_version',28)]:
        body=header.split('struct '+name+' {')[1].split('};')[0]
        pos=0
        for bits,key,count in re.findall(r'\bu(8|16|32)\s+(\w+)(?:\[(\d+)\])?;',body):
            structs[key]=pos
            pos+=int(bits)//8*int(count or 1)
        require(pos==expected,'wire layout '+name)
    fields={'touch_data_addr':44,'touch_data_head_len':48,'point_struct_len':50,'screen_max_x':16,
            'screen_max_y':18,'config_id':4,'config_version':8,'patch_pid':10,'patch_vid':18}
    require(all(structs[k]==v for k,v in fields.items()),'wire offset mismatch')
    return fields
def main():
    os.umask(0o077)
    _,_,_,assets,_=inputs()
    fields=layout()
    fw=(ASSETS/'goodix_firmware_vermeer.bin').read_bytes()
    n,h=struct.unpack_from('<II',fw)
    require(len(fw)==n+8 and sum(i[0] for i in struct.iter_unpack('<H',fw[8:]))&0xffffffff==h,'firmware length or sum')
    require(fw[17:25].rstrip(b'\0')==b'9916R' and 'patch_vid:'+fw[25:29].hex() in assets['info'],'touch firmware identity')
    cfg={}
    for flag in ['','_SelfDis']:
        name='goodix_cfg_group_vermeer'+flag+'.bin'
        b=(ASSETS/name).read_bytes()
        require(len(b)==struct.unpack_from('<I',b)[0] and sum(b[5:])&255==b[4] and b[9]==1,'sensor config checksum')
        off=struct.unpack_from('<H',b,16)[0]
        require(off==18 and struct.unpack_from('<I',b,off)[0]==len(b)-off and b[off+21:off+29]==fw[17:25],'sensor package')
        payload=off+(4+15+2+8+8+9+4+6)+(14*4+9)
        cid=struct.unpack_from('<I',b,payload+30)[0]
        cfg[name]=dict(config_id=f'{cid:08x}',version=f'{b[payload+34]:02x}',sha256=sha(ASSETS/name),
                       matches_live='config_id:'+f'{cid:08x}' in assets['info'] and 'config_version:'+f'{b[payload+34]:02x}' in assets['info'])
    require([v['matches_live'] for v in cfg.values()]==[True,False],'wrong Goodix config selection')
    ini=(ASSETS/'vermeer_thp_config.ini').read_text()
    for k,v in [('super_resolution',100),('display_x_resolution',1440),('display_y_resolution',3200),
                ('x_flip',0),('y_flip',0),('xy_flip',0),('rate_default',240)]:
        require(re.search(r'(?m)^\s*'+k+'='+str(v)+r'\s*$',ini),'THP configuration '+k)
    flags=['-std=c11','-Wall','-Wextra','-Werror']
    exe=B/'test-9916r-clt'
    subprocess.run([CLT+'/usr/bin/clang','-isysroot',CLT+'/SDKs/MacOSX.sdk',*flags,'-O1','-g',
        '-fsanitize=address,undefined','-fno-sanitize-recover=all',D/'goodix_9916r.c',D/'test_9916r.c','-o',exe],check=True)
    result=subprocess.check_output([exe],text=True,timeout=30).strip()
    sdk=subprocess.check_output(['xcrun','--sdk','iphoneos','--show-sdk-path'],text=True).strip()
    subprocess.run(['clang',*flags,'-Os','-ffreestanding','-fno-stack-protector','-fno-builtin','-mkernel',
        '-mgeneral-regs-only','-isysroot',sdk,'-target','arm64e-apple-ios27.0','-c',D/'goodix_9916r.c','-o',OBJ],check=True)
    syms=[l.split()[-1] for l in subprocess.check_output(['nm','-g',OBJ],text=True).splitlines()]
    require(len(syms)==6 and all(s.startswith('_k70_9916_') for s in syms) and not subprocess.check_output(['nm','-u',OBJ]),'target object')
    save(REPORT/'vermeer-goodix.json',dict(patch_pid='9916R',patch_vid=fw[25:29].hex(),valid_fw_checksum=True,
         firmware_sha256=sha(ASSETS/'goodix_firmware_vermeer.bin'),configs=cfg,configured_flip=[0,0,0],
         thp_rate_default=240,protocol_source=revision(G),wire_offsets=fields,arm64e_sha256=sha(OBJ),
         source_sha256=sha(D/'goodix_9916r.c'),symbols=syms,host_test=result,asan=True,ubsan=True,live_spi_tested=False,
         input_type='regular contacts only, synthetic frames',thp_decoder=False,hid_delivery=False))
    print(result,'arm64e',sha(OBJ))
if __name__=='__main__':main()
