"""Recognize a return-false stub in our own diagnostic NativeUfs driver, fail closed otherwise."""
import sys,struct
from iphone import KIT, require
def inspect_start(binary,address):
    sys.path.insert(0,str(KIT))
    from kc_image import Image
    im=Image(binary)
    if im.entries:
        im=Image(binary,im.entries['com.apple.kernel'][1])
    text=im.read(address,32)
    words=list(struct.unpack('<8I',text))
    ptr=0
    # A leaf may carry BTI or signed-return markers. No call, MMIO, load or conditional accepted.
    if words[ptr]==0xd503245f:ptr+=1
    pac=words[ptr] in (0xd503237f,0xd503233f)
    if pac:ptr+=1
    require(words[ptr] in (0x52800000,0x2a1f03e0,0xd2800000,0xaa1f03e0),
            'expected zero return value: '+text[:16].hex())
    ptr+=1
    require(words[ptr] in ((0xd65f0fff,0xd65f0bff) if pac else (0xd65f03c0,)),'expected immediate return: '+text[:16].hex())
    return dict(symbol='NativeUfs::start',code=text[:4*(ptr+1)].hex(),returns_false_before_io=True)

def audit_fileset(binary,expected):
    """Verify the final prelinked kernel too. Do not rely on its unlinked input."""
    sys.path.insert(0,str(KIT))
    from kc_image import Image
    image=Image(binary)
    require('com.apple.kernel' in image.entries,'no kernel in MH_FILESET')
    core=Image(binary,image.entries['com.apple.kernel'][1])
    index=core.symbols()
    names={name:addr for addr,values in index.items() for name in values if name.startswith('_k70_9916_')}
    require(len(names)==6 and set(names)==set(expected['decoder_symbols']),'decoder lost at prelink')
    starts=[a for a,n in index.items() if '__ZN9NativeUfs5startEP9IOService' in n]
    require(len(starts)==1,'no unique storage entry')
    result=inspect_start(binary,starts[0])
    require(result==expected['storage_start'] and result['returns_false_before_io'],'storage gate changed')
    return result
