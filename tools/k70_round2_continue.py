"""Per-command temporary boot and closed-loop evidence for the bound vermeer.
No device enumeration outside the existing transport. No flash, slot or user-volume operation.
"""
import os,sys,re,json,subprocess,time
from pathlib import Path
from k70_round2_trial import (load,once,sha,output,attached,selected_route,target,require,
    locked_main,ROOT,REPORT,FASTBOOT,BASELINE_PATH,now,RouteError,follow_boot,parse,capture,
    validate,read_fastboot_vars,verify_fastboot_vars,snapshot)
BASE='r2-20261216-1149'
B=REPORT/BASE
BATCHES={'lowfield':159,'lowjoint':223,'lowarp':296,'lowarpoff':296,'lowquick':212,'lowcombo':201,'lowpair':191,'lowhand':296,'lowboard':226,'lowclient':248,'lowmetal':202,'lowalt':220,'lowmag':220,'lowreg':140,'lowmotion':180,'lowtrack':240,'lowctrl':270,'lowbench':270,'lowshop':270,'lowakd':315,'lowphotos':310,'lowpath':220,'lowstore':282,'lowbase':270,'lowtest':270,'lowalbum':300,'rpc':190,'clk':210,'rail':120,'motion':160,'reg':130,'perm':130,'control':270,'bench2':270,'store2':270,'shop':270,'photos':310,'live':330,'fp':110}
def verify_build(build,role):
    img=validate(build,role)
    args=build['kernel_args'].split()
    d=build['variant'].removesuffix('-'+role)
    require(re.fullmatch(BASE+'-[a-z0-9]+-k3',d) is not None,'foreign build')
    cooled=role.startswith('low') or d.split('-')[-2] not in tuple('abcdefg')
    require(('cpufreq-cap=1056' if cooled else 'cpufreq-cap=1490') in args and not any(x.startswith('cpufreq-boost=') for x in args) and
        'unsigned boostEn = 0,' in (ROOT/'build/vermeer-v57ap/full-bringup'/d/'vermeer/package/CpuFreqProbe.cpp').read_text(),'cool profile')
    require('wifi=5' in args and 'audio=5' in args and 'bluetooth=1' in args,'workload mismatch')
    for key in ('camera','sensors','fingerprint','r3perms','d5test','k70-bench-ui','k70-selftest-photos','rtc-check','krtc','chg-diag','k70-irq','d4limits','sscalt','cmread','gwdiag','iparp'):
        present=[x for x in args if x.startswith(key+'=')]
        opts={'lowfield':['sensors=5','krtc=1','sscalt=5'],'lowjoint':['camera=4','sensors=5','krtc=1','gwdiag=1','iparp=1'],'lowarp':['sensors=5','krtc=1','gwdiag=1','cmread=2','iparp=1'],
              'lowarpoff':['sensors=5','krtc=1','gwdiag=1','cmread=2','iparp=0'],
              'lowquick':['sensors=5','krtc=1','gwdiag=1','iparp=1'],'lowcombo':['camera=4','sensors=5','krtc=1','sscalt=4'],'lowpair':['sensors=5','krtc=1','sscalt=4'],'lowhand':['sensors=5','krtc=1','gwdiag=1','cmread=2'],'lowboard':['sensors=5','krtc=1','sscalt=3','camera=4'],'lowclient':['sensors=5','krtc=1','d4limits=1','cmread=1'],'lowmetal':['krtc=1','d4limits=1'],'lowalt':['sensors=5','krtc=1','sscalt=3'],
              'lowmag':['sensors=5','krtc=1','sscalt=2'],'lowreg':['sensors=4','rtc-check=1'],'lowmotion':['sensors=5'],'lowtrack':['sensors=5','krtc=1','rtc-check=1'],'lowctrl':['k70-bench-ui=1','k70-irq=0'],
              'lowbench':['k70-bench-ui=1'],'lowshop':['d5test=1'],'lowakd':['d5test=1'],'lowphotos':['k70-selftest-photos=1'],'lowpath':[],
              'lowstore':['krtc=1','d5test=1'],'lowbase':['krtc=1','k70-bench-ui=1','k70-irq=0'],
              'lowtest':['krtc=1','k70-bench-ui=1'],'lowalbum':['krtc=1','k70-selftest-photos=1'],'motion':['sensors=5'],'rail':['camera=3'],'clk':['krtc=1','rtc-check=1'],'reg':['sensors=4','rtc-check=1'],'rpc':['sensors=3','rtc-check=1'],'perm':['r3perms=1'],'shop':['d5test=1','krtc=1'],'store2':['d5test=1'],'control':['k70-bench-ui=1','k70-irq=0'],
              'bench2':['k70-bench-ui=1'],'photos':['k70-selftest-photos=1'],'fp':['camera=0','sensors=0','fingerprint=1'],
              'live':['camera=2','sensors=5','fingerprint=1','krtc=1','chg-diag=1']}[role]
        require(present==[x for x in opts if x.startswith(key+'=')],key+' mismatch')
    return img
def boot(tag,role,build):
    image=verify_build(build,role)
    attempts=sorted(B.glob('attempt-*.json'))
    ref=load(B/'released.json')
    failures=0
    for f in attempts:
        old=load(f)['tag']
        r=load(output(old,'summary.json'))
        require(r.get('protected') and r['apfs']['closed'] and not r['apfs'].get('dirty'),'unclean shutdown')
        if r.get('safety_stop'):
            # Only the manually reviewed clk1 thermal shutdown, never a future
            # failure. Keep the signed-off evidence separate from the raw record.
            require(old==BASE+'-clk1' and r.get('safety_events')==['safety:thermal'] and
                    sha(output(old,'summary.json'))=='e060566f152efc00de3fd923401a91e59db45f2d600ceec2b88da356559a4ca2' and
                    sha(output(old,'after.json'))=='6afbac043e65bd7eee5d30314b0da5ded1f9d63a2b4c69710082fbbdae376ac0' and
                    sha(B/'afterheat.log')=='9ff67caee6854f0b7dc70cd955b782268873cfdea2924f879c11748329720fb0' and
                    'cpufreq-cap=1056' in build['kernel_args'].split()
                    and role!='clk','review needed')
        ref=load(output(old,'after.json'))
        failures=0 if r.get('args_seen') and r['apfs'].get('mount') and r.get('springboard_live') and r.get('backboardd_live') else failures+1
    require(failures<2,'two consecutive failed starts')
    before=snapshot(75)
    require(100<=before['battery_temp_deci_c']<380,'wait for cool battery')
    require(before['identity']['boot_id_sha256']==ref['identity']['boot_id_sha256'],'Android session changed')
    once(output(tag,'before.json'),before)
    def request(run,serial):
        require(attached('adb') is not None,'Android changed')
        try:run(['exec-out','su -c "reboot bootloader"'],12)
        except (OSError,RouteError,subprocess.TimeoutExpired):pass
        return dict(state='REQUESTED')
    requested=now();selected_route(target(),read=request,allow_fastboot=False)
    end=time.monotonic()+48
    while time.monotonic()<end and not attached('fastboot'):time.sleep(.5)
    fb=attached('fastboot');require(fb is not None,'bound bootloader missing')
    try:
        vars=read_fastboot_vars(fb.serial);verify_fastboot_vars(vars,build['bytes'],load(BASELINE_PATH))
        require(fb==attached('fastboot') and sha(image)==build['sha256'],'boot target changed')
    except Exception:
        if fb==attached('fastboot'):subprocess.run([FASTBOOT,'-s',fb.serial,'reboot'],capture_output=True,timeout=15)
        raise
    once(B/f'attempt-{len(attempts)+1:04d}.json',dict(tag=tag,requested=requested,role=role))
    r=subprocess.run([FASTBOOT,'-s',fb.serial,'boot',str(image)],capture_output=True,timeout=60)
    txt=(r.stdout+r.stderr).decode(errors='replace').replace(fb.serial,'[redacted]')
    accepted=r.returncode==0 and txt.count('OKAY')==2 and 'Booting' in txt and 'Writing' not in txt
    once(output(tag,'boot.json'),dict(tag=tag,requested_bootloader_at=requested,build_report=f"full-{build['variant']}-build.json",
          image_sha256=build['sha256'],image_file=build['file'],kernel_args=build['kernel_args'],getvar=vars,fastboot_log=txt,
          fastboot_exit=r.returncode,command_accepted=accepted,flash=False,partition_writes=0))
    require(accepted,'temporary boot was not accepted')
    print('temporary boot accepted',tag,flush=True)
    return before

def main():
    os.umask(0o077)
    op=sys.argv[1]
    verify_only=op.startswith('verify-')
    op=op.removeprefix('verify-')
    require(op=='close' or op in BATCHES,'role')
    label=sys.argv[2] if len(sys.argv)>2 else op
    require(re.fullmatch('[a-z0-9-]{2,28}',label),'invalid name')
    tag=BASE+'-'+label
    require(not output(tag,'summary.json').exists(),'completed')
    if not verify_only: require(not list(REPORT.glob('full-'+tag+'-*')),'already used')
    if op=='close':
        require(not (B/'released.json').exists(),'already released')
        prev='r2-20261216-1044-live'
        orig=load(output(prev,'boot.json'))
        verified=load(REPORT/orig['build_report'])
        validate(verified,'live')
        require(verified['sha256']==orig['image_sha256'] and orig['command_accepted'] and load(output(prev,'summary.json'))['running'],'previous evidence')
        before=load(output(prev,'before.json'))
        if not verify_only:
            once(output(tag,'before.json'),before)
            once(output(tag,'boot.json'),dict(previous=prev,source=output(prev,'boot.json').name,image_sha256=orig['image_sha256'],new_boot=False))
            text=capture(tag,'close')
        args=None
    else:
        name=BASE+'-'+sys.argv[3]+'-k3-'+op
        build=load(REPORT/f'full-{name}-build.json')
        require(build['variant']==name,'mismatched variant')
        args=build['kernel_args']
        if not verify_only:
            before=boot(tag,op,build)
            text=follow_boot(tag,op,duration=BATCHES[op],bench=op in ('bench2','control','lowctrl','lowbench','lowbase','lowtest'))
        else:
            require(load(output(tag,'boot.json'))['image_sha256']==build['sha256'],'wrong build')
            before=load(output(tag,'before.json'))
    if verify_only:text=output(tag,'xnu-dmesg.log').read_bytes().decode('utf8','replace')
    row=parse(text,tag,args) if args else parse(text,tag)
    events=[json.loads(v)[3] for v in output(tag,'time.jsonl').read_text().splitlines()]
    row.update(tag=tag,captured_at=now(),log_sha256=sha(output(tag,'xnu-dmesg.log')),
               image_sha256=load(output(tag,'boot.json'))['image_sha256'],args_seen=(args in text if args else None),
               cdc_gaps=events.count('gap'),safety_events=[x for x in events if x.startswith('safety:')])
    row['safety_stop']=bool(row['safety_events'] or row['apfs'].get('dirty') or row['apfs'].get('fs_error') or row['panic_seen']
        or row['forced_watchdog_reset'] or row['image4_demand'] or re.search(r'SMMU fault|reloading after unclean unmount',text,re.I))
    returning=op!='live' or row['safety_stop'] or row['apfs'].get('halt')
    if returning:
        if output(tag,'after.json').exists():shot=load(output(tag,'after.json'))
        else:
            shot=snapshot(165)
            once(output(tag,'after.json'),shot)
        require(shot['identity']['boot_id_sha256']!=before['identity']['boot_id_sha256'],'no new boot')
        row['protected']=True
    else:row['running']=True
    once(output(tag,'summary.json'),row)
    print(tag,row['apfs'],'safety_stop',row['safety_stop'],flush=True)
    if returning:
        require(row['apfs']['closed'] and not row['safety_stop'],'review required')
        if op=='close':once(B/'released.json',shot)
    return 0
if __name__=='__main__':sys.exit(locked_main(main))
