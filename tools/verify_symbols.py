"""Fail on ambiguity before using the vermeer 24A446 donor-symbol identification."""
import sys, json, bisect
from iphone import KIT, ROOT, DECODED, PROFILE, require, digest
FIXTURE=ROOT/'ports/vermeer-v57ap/fileset-vermeer-24A446-symbols.json'
CLT_REF=ROOT/'build/iphone-release-clt/build/xnu/fileset-reference/mach.release.bcm2837.unstripped.noctf'

def verify(native,reference):
    sys.path.insert(0,str(KIT))
    from kc_image import Image,scan
    rule=json.loads(FIXTURE.read_text())
    base=json.loads((ROOT/'build/iphone-prelink/clt/kernel.experimental.map.json').read_text())
    require(rule['inputs']['kernelcache_sha256']==base['inputs']['kernelcache_sha256']==digest(DECODED.read_bytes()),'incorrect symbol donor')
    entry=rule['functions'][0]
    addr=int(entry['original'],16)
    donor=Image(DECODED.read_bytes())
    kernel=Image(donor.data,donor.entries['com.apple.kernel'][1])
    symbol=entry['native_symbol']
    copy='__ZN8OSSymbol11withCStringEPKc'
    outer='__ZN8OSSymbol10withStringEPK8OSString'
    identity={int(k,16):v['name'] for k,v in base['functions'].items()}
    require(identity[0xfffffe000b2a5104]==outer and identity[0xfffffe000b2a5360]==copy,'caller or copy-site identity')
    # 本机适配：Apple clang 21 的 CLT 基准预链接可能已经自动匹配出这个地址。
    # 原断言 'already mapped' 无条件拒绝，会让已经正确映射的情况白跑一轮。
    # 改为：同名正确映射放行，映射成别的符号仍然硬报错。
    # 后续 emit_prelink.py 仍通过 anchor_reviewed() 写入 how='reviewed'，
    # prelink_phone.py:103 的绑定校验不受影响。
    existing=identity.get(0xfffffe000b2a51e0)
    print(f'  0xfffffe000b2a51e0 -> {existing!r} (期望 {symbol})',flush=True)
    require(existing in (None,symbol),'conflicting mapping')
    common={'_strnlen','__ZNK12OSSymbolPool10findSymbolE10smrh_key_t','__ZN12OSSymbolPool12insertSymbolER11OSSharedPtrI8OSSymbolE10smrh_key_tb'}
    def check(im,a):
        starts=im.function_starts()
        index=bisect.bisect_left(starts,a)
        require(index+1<len(starts) and starts[index]==a,'symbol is not a function')
        size=starts[index+1]-a
        buf=im.read(a,size)
        return buf,{v for _,v,_ in scan(buf,a)[0] if v<a or v>=a+size}
    body,nocopy=check(kernel,addr)
    require(digest(body)==entry['original_sha256'] and len(body)==entry['original_size'],'symbol body changed')
    require(check(kernel,0xfffffe000b2a5104)[1]=={addr,0xfffffe000b2a5360},'constructor pair changed')
    for a,is_copy in ((addr,False),(0xfffffe000b2a5360,True)):
        names={identity.get(x) for x in check(kernel,a)[1]}
        require(common<=names and ('_kalloc_ext' in names)==is_copy and ('_memcpy' in names)==is_copy,'donor constructor semantics')
    for path in (native,reference):
        im=Image(path.read_bytes()); allsyms=im.symbols()
        for name,is_copy in ((symbol,False),(copy,True)):
            matches=[v for v,names in allsyms.items() if name in names]
            require(len(matches)==1,'ambiguous comparison symbol '+name)
            refs={n for x in check(im,matches[0])[1] for n in allsyms.get(x,())}
            require(common<=refs and ('_kalloc_ext' in refs)==is_copy and ('_memcpy' in refs)==is_copy,'native constructor semantics')
    return FIXTURE
if __name__=='__main__':
    from iphone import OUT
    from prelink_phone import build
    native=OUT/'kernel/kernel.macho'
    verify(native,CLT_REF)
    print('Two donor constructors and both local symbol sets checked.',flush=True)
    build(native=native,reference=CLT_REF,tag='reviewed',board_symbols=True)
