from k70_round2_trial import output,cdc,now,require
import sys,os,select,time,re,json
def follow_boot(tag,role,*,duration=None,bench=False,observe_timer=False,accepted=None):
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
        media_issued=False
        def ask(cmd):
            nonlocal media_issued
            if cmd=='vpu':
                from iris_window import allowed
                if media_issued or risk() or not allowed(tag,role,transcript):
                    note('iris_skipped')
                    return
                media_issued=True
                note(cmd)
                if os.write(fd,b'vpu\n')!=4:raise ConnectionError('short media request')
                return
            assert cmd in ('chglog','m2times','m2reset','ping','m1','m2','m2fps','m3','m4','m5','m6','status','procs','clean_reboot')
            note(cmd)
            if os.write(fd,(cmd+'\n').encode())!=len(cmd)+1:raise ConnectionError('short write')
        def hello():
            read(.35);n=len(transcript);ask('ping');read(1.2)
            require(b'pong K70DBG004' in transcript[n:],'not a live K70')
        def risk():
            if re.search(rb'panic\(cpu|ppaanniicc\(\(|K70 CLEAN REBOOT: starting',transcript,re.I):return 'shutting'
            if b'initial demand write failed' in transcript:return 'image4_demand'
            if re.search(rb'reloading after unclean unmount|data\(st=.{0,140} err=[1-9]|SMMU fault|\[k70-qrtr\].*?down=(?:[2-9]|1[0-9])',transcript,re.I):return 'fault'
            if re.search(rb'cluster_push\(\) failed|disk2: device is not ready|I/O error|\[k70-scratch\] pages=.*?(?:ok=0|oom=1|writes_to_store=[1-9])',transcript,re.I):return 'storage'
            if re.search(rb'thermal_lvl: .*level=(?:[2-9]|1[0-9])|battery\(st=4 .*?temp=(?:4[2-9]|[5-9][0-9])\d\d',transcript):return 'thermal'
            return ''
        try:
            def pinned():
                from k70_ipa import pinned_socket
                u=pinned_socket()
                require(u.get('idVendor')==0x1209 and u.get('idProduct')==1 and
                        u.get('USB Serial Number')=='K70DBG004','CDC identity changed')
            def initial():
                nonlocal fd
                for attempt in range(3):
                    try:
                        pinned()
                        hello()
                        if attempt: note('resumed')
                        return
                    except (OSError, ValueError) as exc:
                        if not isinstance(exc,OSError) and str(exc)!='not a live K70':raise
                        if attempt==2 or risk():raise
                        if not attempt:note('gap')
                        os.close(fd);fd=-1
                        print('initial CDC handshake interrupted, rechecking pinned port',attempt+1,flush=True)
                        time.sleep(2)
                        fd=cdc(15)
            initial()
            at=0;reconnect=0
            steps=[(3,'status'),(29,'m6 m3'),(39,'m6'),(48,'m3 m6'),(59,'m3 m6 m1 m2 m4 m5 procs')]
            limit=(330 if role=='live' else 180) if duration is None else duration
            if role in ('near','tilt'):
                # Leave clearance for normal VFS shutdown before the phone timer.
                import datetime
                age=datetime.datetime.now().timestamp()-datetime.datetime.fromisoformat(accepted).timestamp()
                require(0<=age<150,'clock error')
                limit=min(290,int(320-age)//10*10)
                print('live observation sec',limit,'host age',round(age,2),flush=True)
                # More m6 observations cover the owner action period.
                steps.extend((s,'m6') for s in range(162,limit,2) if s%10 not in (0,2))
                steps.extend((s,'m1 m6') for s in range(165,limit,10))
            require(90<=limit<=330,'capture duration')
            if role in ('qiris','qiris2','qreceipt','qparkcheck','qsrca','qsrcb','qtimer','qtimerb','qifehigh','qdecodehi'):
                require(limit==145 and not bench and not observe_timer and tag=='camera-20261216-2318-'+role,'wrong Iris trial')
                steps.append((105,'vpu'))
            for sec in range(70,limit+1,10):
                steps.append((sec,'m3 m6 m1 m2 m2fps m4 m5 procs status' if sec%30==0 else 'm3 m6'))
            steps.sort()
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
                    fd=cdc(25);pinned();hello();note('resumed')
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

