"""Bind Android boot backups to the signed vendor OTA manifest without touching the phone."""
import base64, hashlib, json, os, re, struct, subprocess, sys, zipfile
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import hashes
from validate import ROOT, SRC, require, digest
from bridge import PRIVATE, REPORT, save, atomic
from boot_snapshot import ALLOWED, SIZES, BLOCKS, UNIT, get_gpt, sha
from board import query

import local_machine

CACHE=ROOT/'cache/stock-vermeer'
HANDSET=PRIVATE/'android'
STOCK=HANDSET/'stock'
# 本机适配：只替换目标机常量，校验逻辑与断言强度完全保持上游原样。
# 缺 318.0 的官方 OTA 时必须显式失败，不允许用手机端哈希顶替厂商签名。
VERSION=local_machine.VERSION
ACTIVE_SLOT=local_machine.ACTIVE_SLOT
FOLDER=PRIVATE/'boot-snapshot'/VERSION
URL=local_machine.OTA_URL
CERT=local_machine.OTA_CERT_SHA256
# AOSP update_metadata.proto 的摘要取决于 schema 本身，与 HyperOS 版本无关，
# 因此沿用上游的可信摘要，不因版本不同而重置。
PROTO='09da1556e3edb9197ca88103b22ea07230a634c004605d4aa1efee6a6ed6e60d'
def load(p): return json.loads(p.read_text())
def metadata():
    if not URL or not CERT:
        raise SystemExit(
            '缺少 318.0 官方 OTA 的 URL 或厂商证书指纹（tools/local_machine.py）。'
            '手机端哈希只能作为来源与一致性证据，不能替代厂商 OTA 签名；'
            '本脚本的校验结果不得改写。')
    sys.path[:0]=[str(ROOT/'tools/env/ota-deps'),str(CACHE)]
    require(digest((CACHE/'update_metadata.proto').read_bytes())==PROTO,'unexpected AOSP schema')
    import update_metadata_pb2 as ota
    blob=(CACHE/'payload-metadata.bin').read_bytes()
    tag,v,s,l=struct.unpack_from('>4sQQI',blob)
    require(tag==b'CrAU' and v==2 and len(blob)==24+s+l,'payload header')
    data=blob[:24+s]
    props=dict(t.split('=',1) for t in (CACHE/'payload_properties.txt').read_text().splitlines() if t)
    require(len(data)==int(props['METADATA_SIZE']) and
            base64.b64decode(props['METADATA_HASH'],validate=True)==hashlib.sha256(data).digest(),'metadata hash')
    with zipfile.ZipFile(HANDSET/'vendor/otacerts.zip') as z:
        require(len(z.namelist())==1,'unexpected certificate store')
        cert=x509.load_pem_x509_certificate(z.read(z.namelist()[0]))
    require(cert.fingerprint(hashes.SHA256()).hex()==CERT,'unexpected vendor certificate')
    sigs=ota.Signatures.FromString(blob[len(data):]).signatures
    require(len(sigs)==1 and len(sigs[0].data)==256,'unexpected signature count or size')
    cert.public_key().verify(sigs[0].data,data,padding.PKCS1v15(),hashes.SHA256())
    manifest=ota.DeltaArchiveManifest.FromString(data[24:])
    facts=load(HANDSET/'vendor/summary.json')['facts'].splitlines()
    package=dict(t.split('=',1) for t in (CACHE/'ota-metadata.txt').read_text().splitlines() if t)
    require(load(CACHE/'location.json')['url']==URL and package['pre-device']=='vermeer' and
            package['post-build-incremental']==VERSION and package['post-build']==facts[0] and
            manifest.security_patch_level==facts[2]==package['post-security-patch-level'] and
            str(manifest.max_timestamp)==facts[1]==package['post-timestamp'] and
            manifest.minor_version==0 and manifest.block_size==4096,'wrong build, device, timestamp or patch')
    return manifest,digest(data)

def recover_gpt():
    # Validate saved metadata sectors again without a USB connection or any block device.
    saved=load(FOLDER/'gpt.json')
    from tempfile import TemporaryDirectory
    for disk,size in BLOCKS.items():
        last=size//UNIT-1
        data={}
        for label,lba in [('main',1),('backup',last)]:
            hdr=(FOLDER/(disk+'-'+label+'.header')).read_bytes()
            require(len(hdr)==UNIT,'saved header length')
            data[lba]=hdr
            data[struct.unpack_from('<Q',hdr,72)[0]]=(FOLDER/(disk+'-'+label+'.entries')).read_bytes()
        def read(cmd,timeout):
            return data[int(re.search(r'skip=(\d+)',cmd)[1])]
        with TemporaryDirectory() as dest:
            checked=get_gpt(read,disk,Path(dest))
        require(checked==saved[disk],'saved GPT metadata differs')
    return saved

def verify_copies(manifest):
    snap=load(FOLDER/'manifest.json')
    require(snap['state']=='SNAPSHOT_VERIFIED' and set(snap['images'])==set(ALLOWED) and
            snap['os']==VERSION and snap['active_slot']=='_'+ACTIVE_SLOT,'unexpected backup set')
    inputs={p.partition_name:p.new_partition_info for p in manifest.partitions}
    result={}
    for name,total in ALLOWED.items():
        part,slot=name.rsplit('_',1)
        entry=inputs[part]
        image=FOLDER/(name+'.img')
        require(0<entry.size<=total and image.stat().st_size==total,'partition image bounds')
        with image.open('rb') as f:
            h=hashlib.sha256(); remaining=entry.size
            while remaining:
                chunk=f.read(min(8<<20,remaining));require(chunk,'short image')
                remaining-=len(chunk);h.update(chunk)
            signed=h.digest()
            while more:=f.read(8<<20): h.update(more)
        require(h.hexdigest()==snap['images'][name]['sha256'] and snap['images'][name]['mac_matches_phone'],'backup hash mismatch: '+name)
        result[name]={'size':total,'ota_bytes':entry.size,'signed_range_matches':signed==entry.hash,
                      'full_partition_verified_against_device':True}
        if slot==ACTIVE_SLOT:require(signed==entry.hash,'active slot does not match the signed OTA: '+name)
    return result

def dtb_images(vendor):
    require(vendor[:8]==b'VNDRBOOT','vendor image header')
    v,page,_,_,rd=struct.unpack_from('<5I',vendor,8)
    hs,size=struct.unpack_from('<II',vendor,2096)
    require((v,page,hs)==(4,4096,2128),'unexpected vendor boot header')
    at=page+((rd+page-1)//page)*page; end=at+size
    require(end<=len(vendor),'DTB list bounds')
    result=[]
    while at<end:
        magic,n=struct.unpack_from('>II',vendor,at)
        require(magic==0xd00dfeed and 40<=n<=end-at,'invalid DTB entry')
        result.append(vendor[at:at+n])
        at+=n
    return result

def overlays(data):
    magic,total,header,entry,n,offset,page,v=struct.unpack_from('>8I',data)
    require((magic,header,entry,page,v)==(0xd7b7ab1e,32,32,4096,0) and
            header<=offset and offset+entry*n<=total<=len(data),'DTBO table header')
    blobs=[]
    for i in range(n):
        length,start=struct.unpack_from('>II',data,offset+entry*i)
        require(40<=length and offset+entry*n<=start and start+length<=total and
                struct.unpack_from('>II',data,start)==(0xd00dfeed,length),'invalid DTBO entry')
        blobs.append(data[start:start+length])
    return blobs

def merge():
    raw=load(HANDSET/'readback.json')['readback']
    a,b=[int(re.search('BOARD ro[.]boot[.]'+k+r'_idx (\d+)\n',raw)[1]) for k in ['dtb','dtbo']]
    # 本机适配：上游硬断言 (2,54)；本机 bootloader 实际选中 (2,53)，
    # 且 53 是 54 的超集（多 11 个 fragment），用 54 会静默丢配置。
    require((a,b)==(local_machine.DTB_IDX,local_machine.DTBO_IDX),'unexpected selected indices')
    bases=dtb_images((FOLDER/'vendor_boot_b.img').read_bytes())
    ovs=overlays((FOLDER/'dtbo_b.img').read_bytes())
    base=STOCK/f'base-{a}.dtb'; overlay=STOCK/f'overlay-{b}.dtbo'; out=STOCK/'merged.dtb'
    atomic(base,bases[a]); atomic(overlay,ovs[b])
    if not out.exists() or not (STOCK/'merge.json').exists() or load(STOCK/'merge.json')!=[sha(base),sha(overlay),sha(out)]:
        subprocess.run(['fdtoverlay','-i',base,'-o',out,overlay],check=True)
        out.chmod(0o600)
        save(STOCK/'merge.json',[sha(base),sha(overlay),sha(out)])
    return {'base_count':len(bases),'overlay_count':len(ovs),'selected_base':a,'selected_overlay':b,
            'base_sha256':sha(base),'overlay_sha256':sha(overlay),'merged_sha256':sha(out)}
def main():
    os.umask(0o077)
    manifest,sha_payload=metadata()
    gpts=recover_gpt()
    copies=verify_copies(manifest)
    report={'build':VERSION,'ota_url':URL,'metadata_cert_sha256':CERT,'metadata_sha256':sha_payload,
            'ota_metadata_signature_verified':True,'signed_metadata_is_not_full_zip':True,
            'active_slot':ACTIVE_SLOT,'images':copies,
            'active_signed_matches':sum(v['signed_range_matches'] for k,v in copies.items() if k.endswith('_'+ACTIVE_SLOT)),
            'other_slot_same_as_active_ota':sum(v['signed_range_matches'] for k,v in copies.items() if not k.endswith('_'+ACTIVE_SLOT)),
            'dt':merge(),'gpt':{}}
    for k,g in gpts.items():
        parts=sorted(g['entries'].values(),key=lambda p:p['first_lba'])
        gaps=[y['first_lba']-x['last_lba']-1 for x,y in zip(parts,parts[1:])]
        report['gpt'][k]={'entries':len(parts),'matched_copies':g['matched_gpt_copies'],'crc_verified':True,
                          'largest_gap_between_partitions_bytes':max(gaps)*UNIT,'free_tail_bytes':g['free_end_lbas']*UNIT,
                          'has_unixnu':'unixnu' in g['entries']}
    save(REPORT/'stock-verification.json',report)
    print('PASS',len(copies),'images, current signed ranges',report['active_signed_matches'],'alternate matches',report['other_slot_same_as_active_ota'],report['gpt'])
if __name__=='__main__':main()
