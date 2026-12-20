"""One standard Iris core power-up while independently observing SPMI.
Not a video decode and not a camera data source.
"""
import re
def allowed(tag,role,raw):
    if not __debug__ or role not in ('qiris','qiris2','qreceipt','qparkcheck','qsrca','qsrcb','qtimer','qtimerb','qifehigh','qdecodehi') or tag!='camera-20261216-2318-'+role:return False
    need=(b'[k70-video] Iris3 probe ok=1 st=6 err=0 bank=0x24000106',
          b'[k70-video] VideoToolbox paravirt attach=1',
          b'[k70-imx-mediapre] cold=1 own_votes=0 frames=0',
          b'[k70-imx-index] rc=0 entries=768 equal=1 peripheral_reads=56 writes=0 frames=0',
          b'[k70-fp] disabled via fingerprint=0',b'[k70-m5] audio(st=0 ',
          b'cap(st=0 rc=0 ask=0 ret=0 bytes=0 peak=0 mean=0 nz=0)')
    if any(t not in raw for t in need):return False
    if any(k in raw for k in (b'[k70-imx-media]',b'[k70-imx-rcg]',b'[k70-imx-map]',b'[k70-imx-power]',b'fuxi mic-cap:',
           b'[fuxi-vstep]',b'[k70-video] selftest',b'PAS9 FW selftest',b'SMMU fault',b'panic(cpu',b'K70 CLEAN REBOOT')):return False
    if raw.count(b'[k70-imx-mediapre]')!=1:return False
    if role in ('qparkcheck','qsrca','qsrcb','qtimer','qtimerb','qifehigh','qdecodehi'):
        if any(k in raw for k in (b'[k70-imx-timer]',b'[k70-imx-ifehigh]',b'[k70-imx-ifepower]',b'[k70-imx-spis]',b'[k70-imx-coreclk]',b'[k70-imx-ifeparent]')):return False
        if any(k in raw for k in (b'[k70-vvote',b'[k70-imx-wake]',b'[k70-imx-phasepll]',b'[k70-imx-cci]',b'[k70-imx-link]')):return False
        if raw.find(b'[k70-fp] disabled via fingerprint=0')>=raw.find(b'[k70-imx-mediapre]'):return False
        if b'[k70-scratch] attach memory=1 persistent=0 direct=0 seed=32212254720' not in raw:return False
        if b'[k70-cam-board] pairs=2 id_ok=1 config_ok=1 ldo_writes=0 cleanup=1 power=0 frames=0' not in raw:return False
    status=[x for x in raw.split(b'\n') if b'[k70-m2] video(' in x]
    if len(status)<2 or any(b'video(st=6 err=0 bank=0x24000106 irqs=0 core=1 fw_rc=0 cc=0x0 rpmh=0x0 vtpv=1/2 opens=0 msgs=0 ' not in s for s in status):return False
    temp=re.findall(rb'\] battery\(st=4 [^\n)]*?temp=(-?\d+)',raw)
    level=re.findall(rb'thermal_lvl: \[thermal level\] st=2 level=(\d+)',raw)
    if len(temp)<3 or len(level)<3 or any(int(x) for x in level) or any(not 0<int(v)<4200 for v in temp):return False
    pages=set(re.findall(rb'\[k70-imx-buck\] phase=([01]) page=(0x\w+) status=0x8[7f] enable=0x80 selector=[1-9]\d+ mode=0x7',raw))
    return pages=={(p,x) for p in (b'0',b'1') for x in (b'0x49b',b'0x4a1',b'0x4aa',b'0x5a7')}
