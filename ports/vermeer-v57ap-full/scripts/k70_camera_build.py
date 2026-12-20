"""Apply the per-file size option to a private, frozen build tree.
Do not modify the shared compiler script, prelink bounds or input kernels.
"""
import difflib,hashlib
from pathlib import Path

OLD='7662b56deeb5b58721bcb25e9d97457300958a2f8b73a78436ae5829116153a8'
def optimize(tree,patch,mode,qualification=None,ife_profile=0,bank_survey=False,slot=2,pll=None,control=False,phy=0,supply=0,wide=0,rxjoin=0,hfi=False,rxbind=False,rxpath=False,rxpm=False,rxlatch=False,rxdefer=False,rxcache=False,rxwmctl=False,rxstreamirq=False,rxcapture=False,rxburst=False,rxlive=False):
    p=tree/'scripts/build_k70_touch_hid_27.py'
    if not __debug__ or p.is_symlink() or patch.exists() or 'src-r2-' not in tree.name:
        raise ValueError('expected a fresh local build snapshot')
    data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()!=OLD:raise ValueError('unreviewed build script')
    text=data.decode()
    old="compile_from_record(cxx_rec, pkg / 'K70CameraProbe.cpp', OUT / 'K70CameraProbe.o', extra=m6_inc, is_cpp=True)"
    if not isinstance(mode,int) or mode not in (6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23):raise ValueError('unknown test')
    flags=['-Oz',f'-DK70_IMX_TEST={mode}']
    if mode==23:
        if type(supply) is not int or supply not in (1,2,3,4,5,6,7,8,9,10,11):raise ValueError('unqualified supply check')
        flags.append(f'-DK70_SUPPLY_STAGE={supply}')
    elif supply:raise ValueError('unexpected regulator check')
    if type(rxjoin) is not int or rxjoin not in (0,1,2,3,4,5,6):raise ValueError('unexpected shared RX profile')
    if rxjoin:
        if mode!=23 or supply!=11:raise ValueError('missing confirmed media clock parent')
        flags.append(f'-DK70_RX_JOIN={rxjoin}')
    if type(hfi) is not bool:raise ValueError('bad HFI receipt option')
    if hfi:
        if rxjoin not in (5,6):raise ValueError('HFI receipt requires powered receiver profile')
        flags.append('-DK70_IRIS_REPLY=1')
    if type(rxpath) is not bool or (rxpath and not rxbind):
        raise ValueError('powered path requires mapped sensor standby')
    if type(rxbind) is not bool:raise ValueError('unexpected memory option')
    if type(rxpm) is not bool or (rxpm and not rxpath and rxjoin!=6):
        raise ValueError('runtime PM requires powered receive path')
    if rxpm:flags.append('-DK70_RX_PM=1')
    if type(rxlatch) is not bool or (rxlatch and not (rxpath and rxpm and rxbind and rxjoin==5)):
        raise ValueError('a powered RDI control trial requires a runtime PM hold in standby')
    if rxlatch:flags.append('-DK70_RX_LATCH=1')
    if type(rxdefer) is not bool or (rxdefer and not (rxlatch and hfi)):
        raise ValueError('deferred CSID requires checked standby and video reply')
    if rxdefer:flags.append('-DK70_RX_DEFER=1')
    if type(rxcache) is not bool or (rxcache and not rxdefer):
        raise ValueError('wired worker cache transition requires deferred source')
    if rxcache:flags+=['-DK70_RX_CACHE=1','-DK70_CAMERA_KERNEL_CACHE=1']
    if type(rxwmctl) is not bool or (rxwmctl and not rxcache):
        raise ValueError('WM23 standby requires checked pages')
    if rxwmctl:flags+=['-DK70_RX_WMCTL=1']
    if type(rxstreamirq) is not bool or (rxstreamirq and not rxwmctl):
        raise ValueError('frame IRQ requires exclusive WM23 worker')
    if rxstreamirq:flags+=['-DK70_RX_STREAMIRQ=1']
    if type(rxcapture) is not bool or (rxcapture and not (rxstreamirq and rxjoin==5 and rxbind and rxpm)):
        raise ValueError('capture requires all isolated hardware stages')
    if rxcapture:flags+=['-DK70_RX_CAPTURE=1']
    if type(rxburst) is not bool or (rxburst and not rxcapture):
        raise ValueError('burst requires capture')
    if rxburst:flags+=['-DK70_RX_BURST=1']
    if type(rxlive) is not bool or (rxlive and not rxcapture):
        raise ValueError('live requires capture')
    if rxlive:flags+=['-DK70_RX_LIVE=1']
    if rxbind:
        if rxjoin!=5 or not hfi or slot!=2 or bank_survey or ife_profile:
            raise ValueError('isolated mapped standby only')
        flags+=['-DK70_RX_BIND=1','-DK70_BANK_SURVEY=7','-DK70_BUFFER_PROOF=1']
        if rxpath:flags+=['-DK70_RX_PATH=1','-DK70_PARKED_SPI=1','-DK70_IFE_PROFILE=13']
    if rxjoin==6:
        if not hfi or slot!=2:raise ValueError('only checked slot 2 packet metadata')
        flags.append('-DK70_METADATA_ONLY=1')
    if mode==22:
        if type(phy) is not int or phy not in (1,2,3,4,5,6,7,8,9,10):raise ValueError('unqualified PHY stage')
        flags.append(f'-DK70_PHY_STAGE={phy}')
    elif phy:raise ValueError('unexpected PHY test')
    if control:
        if mode!=18 or control is not True:raise ValueError('invalid selector test')
        flags.append('-DK70_VIO_CONTROL=1')
    if mode==21:
        if type(pll) is not int or pll not in (0,3):raise ValueError('unexpected camera source')
        flags.append(f'-DK70_CAM_PLL={pll}')
    elif pll is not None:raise ValueError('unexpected PLL selector')
    if bank_survey:
        if mode!=14 or not (bank_survey is True or bank_survey in ('irq','park','reserve','attribute','domain','route','buffers','joined','sealed','meter')):
            raise ValueError('invalid bank survey')
        flags.append('-DK70_BANK_SURVEY='+{'irq':'2','park':'3','reserve':'4','attribute':'5','domain':'6','route':'7','buffers':'7','joined':'7','sealed':'7','meter':'7'}.get(bank_survey,'1'))
        if bank_survey in ('buffers','joined','sealed','meter'):flags.append('-DK70_BUFFER_PROOF=1')
    elif mode==14:raise ValueError('retired first-generation translation test')
    if type(wide) is not int or wide not in (0,1,2):raise ValueError('bad wide supply stage')
    if wide:
        if slot!=0 or mode!=15+wide or not qualification or qualification.get('wide_only_stream')!=67 or qualification.get('enabled_together')!=93 or qualification.get('never_enable')!='pm_humu_l16':
            raise ValueError('expected measured OVX8000 rails')
        if qualification.get('active_settings',{}).get('cam_vdig')!=['pm_v6c_l1',1104000,1]:
            raise ValueError('VDIG reference missing')
        flags.append(f'-DK70_WIDE_SELECT={wide}')
    if mode in (16,17,19):
        if mode==19 and slot!=1:raise ValueError('only front RST4 has a qualified handoff')
        if type(slot) is not int or slot not in (0,1,3):raise ValueError('unqualified clock domain')
        if mode==17 and slot==0:
            if wide!=2 or qualification.get('model')!='ofilm_ovx8000_wide_i' or qualification.get('observed_l16b_off')!=175:
                raise ValueError('missing OVX8000 identity references')
        elif mode==17:
            if slot not in (1,3) or not qualification or qualification['slot']!=slot or qualification['reading_optical_data']:
                raise ValueError('unexpected active module or stream')
            if (qualification['samples'],qualification['identity'])!={1:(36,0x5616),3:(27,0x02e0)}[slot]:
                raise ValueError('unverified module supply reference')
        flags.append(f'-DK70_AUX_SLOT={slot}')
    elif slot!=2:raise ValueError('invalid auxiliary slot')
    if bank_survey in ('joined','sealed','meter'):
        if mode!=14 or ife_profile:raise ValueError('only one fixed dry configuration')
        flags+=['-DK70_DRY_JOIN=1','-DK70_IFE_PROFILE=13']
        if bank_survey in ('sealed','meter'):flags.append('-DK70_PARKED_SPI=1')
        if bank_survey=='meter':flags.append('-DK70_RDI_METER=1')
    elif mode==15:
        if type(ife_profile) is not int or ife_profile not in (1,2,3,4,5,6,7,8,9,10,11,12,13):raise ValueError('unknown receiver profile')
        flags.append(f'-DK70_IFE_PROFILE={ife_profile}')
    elif ife_profile:raise ValueError('unexpected IFE mode')
    if mode in (9,10) or rxjoin in (3,5,6):
        if not qualification or len(qualification)!=2 or any(len(trace)!=2 for trace in qualification.values()):
            raise ValueError('expected independent identity checks')
        for pairs in qualification.values():
            if pairs!=[(0x82,0x33)]*2:raise ValueError('identity mismatch')
        flags+=['-DK70_C1_STARTS='+str(len(qualification)),'-DK70_C1_PAIRS='+str(sum(map(len,qualification.values())))]
    new=old.replace('extra=m6_inc','extra=m6_inc + '+repr(flags))
    if rxpm:
        new=new.replace('extra=m6_inc',"extra=m6_inc + ['-I',iris/'include','-I',iris/'shim','-I',iris/'deps/linux/drivers/media/platform/qcom/iris']")
    if mode>=12:
        new=new.replace('extra=m6_inc',"extra=m6_inc + ['-I',plat,'-I',ROOT/'kits/ArmSmmu4K']")
    if text.count(old)!=1 or new in text:raise ValueError('camera compile input drift')
    changed=text.replace(old,new)
    if wide==2 or (mode==15 and ife_profile in (12,13)) or (mode==23 and supply==11) or (mode==14 and bank_survey in ('buffers','joined','sealed','meter')):
        # This isolated image boots with audio disabled. Keep identical
        # symbols and layout limits. VtHost stays at the default setting.
        call="compile_from_record(c_rec, src, dst, extra=audio_c_inc, is_cpp=False)"
        if changed.count(call)!=1:raise ValueError('audio build command drift')
        changed=changed.replace(call,call.replace('extra=audio_c_inc',
            'extra=audio_c_inc + (["-Oz"] if src.name=="ShengAudioReach.c" else [])'))
    if bank_survey in ('joined','sealed','meter') or rxjoin in (3,4,5,6):
        # Same object set and exports as the reference. No change to prelink ranges.
        for name,inc in [('K70AudioProbe','audio_cpp_inc'),('WifiNet','wifi_inc'),('K70WifiProbe','wifi_inc')]:
            call=f"compile_from_record(cxx_rec, pkg / '{name}.cpp', OUT / '{name}.o', extra={inc}, is_cpp=True)"
            if changed.count(call)!=1:raise ValueError('unverified build option for '+name)
            changed=changed.replace(call,call.replace('extra='+inc,'extra='+inc+" + ['-Oz']"))
    if (mode in (9,10) or bank_survey in ('domain','route','joined','sealed','meter') or (mode==15 and ife_profile in (10,11,13))
        or (mode==23 and (supply==10 or rxjoin in (3,5,6)))):
        # Extra register validation does not fit in the collection's
        # executable gap. Keep the camera checks and the stock layout.
        # Only this translation unit in the media archive needs -Oz.
        call="compile_from_record(cxx_rec, src, OUT / (src.stem + '.o'), extra=iris_inc, is_cpp=True)"
        if changed.count(call)!=1:raise ValueError('video build command drift')
        changed=changed.replace(call,call.replace('extra=iris_inc',
            'extra=iris_inc + (["-Oz"] if src.name=="VtHost.cpp" else [])'))
    if hfi:
        prior='extra=iris_inc + (["-Oz"] if src.name=="VtHost.cpp" else [])'
        if changed.count(prior)!=1:raise ValueError('unexpected Iris build')
        changed=changed.replace(prior,prior+' + (["-DK70_IRIS_REPLY=1"] if src.name=="K70VideoProbe.cpp" else [])')
    if rxlive:
        svc_call="compile_from_record(cxx_rec, pkg / 'K70CameraService.cpp', OUT / 'K70CameraService.o', extra=m6_inc, is_cpp=True)"
        if changed.count(svc_call)!=1:raise ValueError('camera service compile drift')
        changed=changed.replace(svc_call,svc_call.replace('extra=m6_inc',"extra=m6_inc + ['-Oz', '-DK70_RX_LIVE=1']"))
    if rxjoin==6 or rxbind:
        # RAM-only optical trial boots with both of these drivers disabled.
        for name,inc in [('K70HapticsProbe',"['-I', pkg]"),('ShengAudioService','audio_cpp_inc')]:
            call=f"compile_from_record(cxx_rec, pkg / '{name}.cpp', OUT / '{name}.o', extra={inc}, is_cpp=True)"
            if changed.count(call)!=1:raise ValueError('unverified size option for '+name)
            changed=changed.replace(call,call.replace('extra='+inc,'extra='+inc+" + ['-Oz']"))
    with patch.open('x') as f:
        f.writelines(difflib.unified_diff(text.splitlines(True),changed.splitlines(True),
            'a/scripts/'+p.name,'b/scripts/'+p.name))
    p.write_text(changed)
    return hashlib.sha256(p.read_bytes()).hexdigest()
