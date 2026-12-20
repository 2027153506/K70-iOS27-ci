"""Bound K70 only. One action per invocation. No ADB daemon, no flashing or forced reboots."""
import fcntl,os,sys,time,select,subprocess,glob,json,re,shlex
from pathlib import Path
from bridge import target,locked_main,now,save
from transport import route,current
from full_trial import (BASELINE_PATH,REPORT,ROOT,FASTBOOT,require,load,sha,open_cdc_tty,
                        capture_phone_state,verify_against_baseline,read_fastboot_vars,verify_fastboot_vars)
from k70_evidence import parse
from wireless import RouteError
BASE='r2-20261216-1044'
B=REPORT/BASE
TTY='/dev/cu.usbmodemK70DBG0041'
def output(prefix,suffix):return REPORT/('full-'+prefix+'-'+suffix)
def once(path,data):
    with path.open('x') as f:json.dump(data,f,indent=2)
def attached(mode):
    p=current(target())
    return p if p and p.mode==mode else None
# Only use an already running owner ADB transport after Pi fallback, never start or kill a daemon.
# transport:<serial> (USB identity already bound by ioreg) does not list other devices.
def selected_route(digest,read,allow_fastboot=False):
    import socket,pi_probe
    from wireless import trusted_pi
    try:trusted_pi()
    except (RouteError,subprocess.TimeoutExpired) as exc:
        if isinstance(exc,RouteError) and str(exc) not in ('PI_OFFLINE','WIFI_NOT_FOUND'):raise
    else:return route(digest,read=read,allow_fastboot=False)
    p=attached('adb')
    if not p:return dict(state='WAIT_MAC_USB')
    try:sock=socket.create_connection(('127.0.0.1',5037),1)
    except OSError:return route(digest,read=read,usb_only=True,allow_fastboot=False)
    sock.close()
    check=subprocess.run(['lsof','-nP','-iTCP:5037','-sTCP:LISTEN','-Fcu'],capture_output=True,text=True)
    require(check.returncode==0 and check.stdout.splitlines().count('cadb')==1 and ('u'+str(os.getuid())) in check.stdout.splitlines(),'untrusted local transport')
    def run(args,timeout=14):
        require(args[0] in ('shell','exec-out') and p==attached('adb'),'USB changed before call')
        cmd=args[1] if len(args)==2 else shlex.join(args[1:])
        with socket.create_connection(('127.0.0.1',5037),3) as s:
            s.settimeout(timeout)
            with s.makefile('rb') as f:
                for request in ('host:transport:'+p.serial,'exec:'+cmd):
                    payload=request.encode()
                    s.sendall(('%04x'%len(payload)).encode()+payload)
                    if f.read(4)!=b'OKAY':return 1,b'',b'unavailable'
                try:out=f.read(1<<18)
                except (ConnectionResetError,BrokenPipeError):
                    if cmd=='su -c "reboot bootloader"':return 0,b'',b''
                    raise
                return 0,out,b''
    identity=pi_probe.identify(run,p.serial)
    if identity!='MATCH':return dict(state=identity)
    require(p==attached('adb'),'changed before selected read')
    result=read(run,p.serial)
    if result['state']!='REQUESTED':require(p==attached('adb'),'changed after selected read')
    return dict(route='K70_BOUND_USB_EXISTING',**result)

def snapshot(limit=125):
    deadline=time.monotonic()+limit
    def read(run,serial):
        rc,v,_=run(['shell','getprop sys.boot_completed'])
        if rc or v.strip()!=b'1':return {'state':'STARTING'}
        def reader(script,timeout):
            rc,o,_=run(['exec-out',shlex.join(['su','-c',script])],timeout)
            require(rc==0 and b'===STORAGE===' in o,'privileged read incomplete')
            return o.decode()
        return dict(state='OK',shot=capture_phone_state(reader))
    while time.monotonic()<deadline:
        if attached('adb'):
            entry=attached('adb')
            time.sleep(1.5)
            if not entry or entry!=attached('adb'):continue
            r=selected_route(target(),read=read,allow_fastboot=False)
            print('bound Android check',r.get('route'),r.get('state'),flush=True)
            if r['state']=='OK':
                s=r['shot'];verify_against_baseline(s,load(BASELINE_PATH))
                print('14/14 digests, sda+sde GPT, geometry, slot B and identity matched',flush=True)
                s['route']=r['route']
                return s
            require(r['state'] not in ('PRODUCT_MISMATCH','MULTIPLE_TARGETS','USB_UNAUTHORIZED','USB_CHANGED','WIFI_UNAUTHORIZED'),r['state'])
        time.sleep(2)
    raise RuntimeError('No verified Android return')
def cdc(seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if glob.glob('/dev/cu.usbmodemK70DBG*')==[TTY]:
            reg=subprocess.check_output(['ioreg','-p','IOUSB','-w','0'])
            require(reg.count(b'Vermeer XNU Debug@')==1,'CDC target mismatch')
            r=subprocess.run(['lsof','-nP',TTY,TTY.replace('cu.','tty.')],capture_output=True)
            require(r.returncode==1 and not r.stderr and not r.stdout,'CDC busy')
            fd=open_cdc_tty(TTY)
            import termios
            fcntl.ioctl(fd,termios.TIOCEXCL)
            return fd
        time.sleep(.2)
    raise RuntimeError('CDC missing')
def capture(tag,action):
    fd=cdc(5 if action=='close' else 80)
    path=output(tag,'xnu-dmesg.log')
    transcript=bytearray()
    with path.open('xb') as f,output(tag,'time.jsonl').open('x') as idx:
        start=time.monotonic()
        def mark(event):
            print(json.dumps([now(),round(time.monotonic()-start,3),len(transcript),event]),file=idx,flush=True)
        def rx(seconds):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                if not select.select([fd],[],[],max(0,end-time.monotonic()))[0]:continue
                try:data=os.read(fd,16384)
                except BlockingIOError:continue
                except OSError: return False
                if not data:return False
                f.write(data);f.flush();transcript.extend(data);mark('rx')
            return True
        def query(cmd):
            require(cmd in ('ping','status','m1','m2','m2fps','m3','m4','m5','m6','procs','clean_reboot'),'unknown query')
            mark(cmd);require(os.write(fd,(cmd+'\n').encode())==len(cmd)+1,'short CDC write')
        try:
            rx(1);at=len(transcript);query('ping');rx(2)
            require(b'pong K70DBG004' in transcript[at:],'no new K70 pong')
            query('status');rx(.5)
            if action=='close':
                query('m3');rx(.7);query('procs');rx(1.2)
                require(re.search(rb'\[k70-m3\] thermal_lvl: .*level=0 nominal',transcript[at:]),'thermal pressure')
                require(b'[fuxi-ui] SpringBoard[' in transcript[at:] and b'[fuxi-ui] backboardd[' in transcript[at:],'UI unavailable')
            else:
                for sec,cmds in [(28,'m6 m3'),(55,'m6 m1 m2 m3 m4 m5 procs'),(91,'m6 m1 m2 m2fps m3 m4 m5 procs status')]:
                    if not rx(max(0,start+sec-time.monotonic())):break
                    if re.search(rb'panic\(cpu|ppaanniicc\(\(|reloading after unclean unmount|data\(st=.{0,100} err=[1-9]|SMMU fault',transcript,re.I):
                        print('safety stop',flush=True);break
                    for cmd in cmds.split():
                        query(cmd);rx(.45)
                    print('checkpoint',sec,len(transcript),flush=True)
            if action!='live' and not re.search(rb'panic\(cpu|ppaanniicc\(\(|K70 CLEAN REBOOT: starting',transcript):
                query('clean_reboot')
                print('requested graceful VFS shutdown',flush=True)
                rx(110)
            mark('end')
        finally:os.close(fd)
    text=bytes(transcript).decode('utf-8','replace')
    return text
def follow_boot(tag,role,*,duration=None,bench=False,observe_timer=False):
    if observe_timer:
        require(role=='check' and not bench and duration in (95,145),'unexpected autonomous shutdown trial')
    # Early policy transition may reset CDC without rebooting XNU. Only accept the same service,
    # check a fresh nonce-free heartbeat after reenumeration, keep all partial data.
    fd=cdc(88); t0=time.monotonic()
    transcript=bytearray()
    with output(tag,'xnu-dmesg.log').open('xb') as f,output(tag,'time.jsonl').open('x') as idx:
        def note(event):
            print(json.dumps([now(),round(time.monotonic()-t0,3),len(transcript),event]),file=idx,flush=True)
        def read(d):
            end=time.monotonic()+max(0,d)
            while time.monotonic()<end:
                if not select.select([fd],[],[],max(0,end-time.monotonic()))[0]:continue
                try:x=os.read(fd,65536)
                except BlockingIOError:continue
                if not x:raise ConnectionError('USB reseat')
                f.write(x);f.flush();transcript.extend(x);note('rx')
        def ask(cmd):
            assert cmd in ('chglog','m2times','m2reset','ping','m1','m2','m2fps','m3','m4','m5','m6','status','procs','clean_reboot')
            note(cmd)
            if os.write(fd,(cmd+'\n').encode())!=len(cmd)+1:raise ConnectionError('short write')
        def hello():
            read(.35);n=len(transcript);ask('ping');read(1.2)
            require(b'pong K70DBG004' in transcript[n:],'not a live K70')
        def risk():
            if re.search(rb'panic\(cpu|ppaanniicc\(\(|K70 CLEAN REBOOT: starting',transcript,re.I):return 'shutting'
            if b'initial demand write failed' in transcript:return 'image4_demand'
            if re.search(rb'reloading after unclean unmount|data\(st=.{0,110} err=[1-9]|SMMU fault|\[k70-qrtr\].*?down=[2-9]',transcript,re.I):return 'fault'
            if re.search(rb'thermal_lvl: .*level=[2-9] |battery\(st=4 .*?temp=(?:4[2-9]|[5-9][0-9])\d\d',transcript):return 'thermal'
            return ''
        try:
            hello()
            at=0;reconnect=0
            steps=[(3,'status'),(29,'m6 m3'),(39,'m6'),(48,'m3 m6'),(59,'m3 m6 m1 m2 m4 m5 procs')]
            limit=(330 if role=='live' else 180) if duration is None else duration
            require(90<=limit<=330,'capture duration')
            for sec in range(70,limit+1,10):
                steps.append((sec,'m3 m6 m1 m2 m2fps m4 m5 procs status' if sec%30==0 else 'm3 m6'))
            if bench:
                # Continuous time samples with one reset before the application loop.
                steps=[(sec,c if sec<112 or sec>248 else 'm3') for sec,c in steps]
                steps.append((106,'m2reset'))
                steps.extend((107+i*.72,'m2times') for i in range(197))
                steps.sort()
            while at<len(steps):
                try:
                    sec,cmds=steps[at]
                    while time.monotonic()-t0<sec and not risk():read(min(2,t0+sec-time.monotonic()))
                    if risk():break
                    for q in cmds.split():
                        ask(q);read(.36)
                        if risk():break
                    if role=='live' and not risk() and sec in (210,270,330):
                        ask('m2times');read(.7)
                        if sec==330:ask('chglog');read(3)
                    at+=1
                    if cmds!='m2times':print('checkpoint',sec,len(transcript),flush=True)
                    if bench and sec>128 and (b'FXBENCH_UI_END' in transcript or b'FXBENCH_DEFER ' in transcript) and cmds=='m2times':
                        note('bench_end')
                        read(4)
                        for q in ('m2times','m2fps','m3','procs','status'):
                            ask(q);read(.5)
                        break
                except OSError:
                    note('gap');os.close(fd);fd=-1;reconnect+=1
                    if risk()=='shutting' or reconnect>3:break
                    time.sleep(1.0)
                    fd=cdc(25);hello();note('resumed')
                    print('reconnected',reconnect,flush=True)
            stop=risk()
            if stop:note('safety:'+stop);print('safety stop',stop,flush=True)
            if fd>=0 and (role!='live' or stop):
                if observe_timer and not stop:
                    note('await_timer')
                    print('waiting for the device timer without sending a reset',flush=True)
                elif stop!='shutting':
                    ask('clean_reboot');print('requested graceful VFS shutdown',flush=True)
                try:read(140)
                except OSError:note('exit_disconnected')
            note('end')
        finally:
            if fd>=0:os.close(fd)
    return bytes(transcript).decode('utf8','replace')

def validate(build,role):
    image=ROOT/build['file'];args=build['kernel_args'].split()
    require(not image.is_symlink() and image.is_file() and image.stat().st_size==build['bytes'] and sha(image)==build['sha256'],'image mismatch')
    require(build['host_verified'] and build['double_pack_identical'] and build['unixnu_only_guard'] and not build['allow_flash'],'guard')
    require('vermeer-root-partition=unixnu' in args and 'data-persist=2' in args and not any(a.startswith('sheng-data-reset') for a in args),'bad volume options')
    require(len({a.partition('=')[0] for a in args})==len(args) and len(build['kernel_args'].encode())<=950,'boot args')
    require('disable-jobs=com.apple.cameracaptured' in args and 'k70-fix-perm=1' not in args,'legacy configuration')
    require('thermal=1' in args and 'vermeer_usb=1' in args,'recovery or thermal input missing')
    require(build['data_seed']==load(REPORT/'full-cand-final-timed-build.json')['data_seed'],'seed changed')
    require(build['variant'].endswith('-'+role),'role mismatch')
    if role=='live':require('k70_reset_s=0' in args and not build['allow_regression'],'expected interactive')
    else:require(build['allow_regression'] and 'k70_reset_s=360' in args,'expected timed')
    return image
def boot(tag,role,build):
    image=validate(build,role)
    attempts=sorted(B.glob('attempt-*.json'))
    require(len(attempts)<3,'attempt budget exhausted')
    require((B/'released.json').exists(),'initial session not verified closed')
    for old in attempts:
        prev=load(old)['tag'];r=load(output(prev,'summary.json'))
        if r.get('thermal_interrupted'):
            require('cpufreq-cap=1490' in build['kernel_args'].split() and ('cpufreq-boost=0' in build['kernel_args'].split() or
                    (build['variant']==BASE+'-c-k3-live' and 'cpufreq-boost=' not in build['kernel_args'] and
                     'unsigned boostEn = 0,' in (ROOT/'build/vermeer-v57ap/full-bringup'/(BASE+'-c-k3')/'vermeer/package/CpuFreqProbe.cpp').read_text())),'use cool profile')
            require((B/'health2.exit').read_text().strip()=='EXIT:0' and 'Thermal Status: 0' in (B/'health2.log').read_text(),'return thermal check required')
        require(r['protected'] and r['apfs']['closed'] and not r['apfs'].get('dirty') and not r.get('safety_stop'),'previous trial needs review')
    if role=='live':
        require(len(attempts)==2 and [load(a)['role'] for a in attempts]==['c1','s'],'trials mismatch')
        require(load(output(BASE+'-s','summary.json'))['sensor_attach'] is True,'listener needs proof of attach')
        require({'sensors=2','camera=2','fingerprint=1','r3perms=1','d5test=1'}<=set(build['kernel_args'].split()),'combined variant')
        require((B/'health4.exit').read_text().strip()=='EXIT:0' and 'Thermal Status: 0' in (B/'health4.log').read_text(),'thermal status check')
    before=snapshot(65)
    require(100<=before['battery_temp_deci_c']<380,'wait for cool battery')
    once(output(tag,'before.json'),before)
    require(before['identity']['boot_id_sha256']==load(B/'released.json')['identity']['boot_id_sha256'] if not attempts else
            before['identity']['boot_id_sha256']==load(output(load(attempts[-1])['tag'],'after.json'))['identity']['boot_id_sha256'],'boot changed')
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
    once(B/f'attempt-{len(attempts)+1}.json',dict(tag=tag,requested=requested,role=role))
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
    resume=sys.argv[1].startswith('verify-')
    role=sys.argv[1].removeprefix('verify-')
    require(role in ('close','c1','s','live'),'role')
    tag=BASE+'-'+role
    if resume:
        require(not output(tag,'after.json').exists() and not output(tag,'summary.json').exists(),'already closed')
    else:require(not list(REPORT.glob('full-'+tag+'-*')),'tag already used')
    if role=='close':
        for r in ('c1','s','live'):validate(load(REPORT/f'full-{BASE}-k1-{r}-build.json'),r)
        text=output(tag,'xnu-dmesg.log').read_bytes().decode('utf8','replace') if resume else capture(tag,role)
        row=parse(text,tag)
    else:
        kern={'c1':'k1','s':'k2','live':'c-k3'}[role]
        build=load(REPORT/f'full-{BASE}-{kern}-{role}-build.json')
        before=load(output(tag,'before.json')) if resume else boot(tag,role,build)
        text=output(tag,'xnu-dmesg.log').read_bytes().decode('utf8','replace') if resume else follow_boot(tag,role)
        if role=='c1' and resume and (B/'c1stop.log').exists():
            # Original files remain untouched. Correlate three segments, flag missing CDC intervals.
            assert '[k70-cam-pmic] mode=id_only addr7=0x2f' in text
            for name in ('c1re.log','c1stop.log'):
                fragment=(B/name).read_bytes().decode('utf8','replace')
                require('pmic=0x3382' in fragment and 'boot-args = ' not in fragment,'segment mismatch')
                text+='\n[CDC GAP '+name+']\n'+fragment
        row=parse(text,tag,build['kernel_args'])
        if role=='c1' and resume:
            row['segments']=[(x.name,sha(x)) for x in (output(tag,'xnu-dmesg.log'),B/'c1re.log',B/'c1stop.log')]
            row['coverage']='gaps; exit recovered after CDC reset; elevated startup temperature; no UI stability verdict'
            row['thermal_interrupted']=True
            row['line_reference']='concatenated with one extra LF and one CDC GAP header before each continuation'

        row['image_sha256']=build['sha256'];row['args_seen']=build['kernel_args'] in text
    row.update(tag=tag,captured_at=now(),log_sha256=sha(output(tag,'xnu-dmesg.log')))
    row['safety_stop']=bool(re.search(r'SMMU fault|reloading after unclean unmount|FORCED WATCHDOG RESET',text,re.I)) or row['panic_seen']
    if role in ('live','s'):
        events=[json.loads(v)[3] for v in output(tag,'time.jsonl').read_text().splitlines()]
        row['cdc_gaps']=events.count('gap')
        row['safety_events']=[ev for ev in events if ev.startswith('safety:')]
        row['safety_stop'] |= bool(row['safety_events'])
    returning=role!='live' or row.get('safety_events') or row['apfs'].get('halt')
    if returning:
        shot=snapshot()
        once(output(tag,'after.json'),shot)
        row['protected']=True
        if role!='close':require(shot['identity']['boot_id_sha256']!=before['identity']['boot_id_sha256'],'no new boot')
    else:row['running']=True
    once(output(tag,'summary.json'),row)
    print(tag,row['apfs'],'safety_stop',row['safety_stop'],flush=True)
    if returning:
        require(row['apfs']['closed'] and not row['safety_stop'],'missing clean closure')
        if role=='close':once(B/'released.json',shot)
    return 0
if __name__=='__main__':sys.exit(locked_main(main))
