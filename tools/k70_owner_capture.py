"""Short local measurements on an existing K70 debug session. Never boots a device.
For display use the cumulative software-observed intervals only. An idle sample
and an uncorroborated window are never automatically labelled a user action.
"""
import sys,time,os,termios,hashlib,re,select,json
from pathlib import Path
from k70_round2_trial import cdc,locked_main,require,now,REPORT
from k70_window import trace
from k70_evidence import parse
TOUCH=re.compile(r'^\[k70-m1\] touch\(req=\d+ done=\d+ step=\d+ err=(-?\d+) frames=(\d+) valid=(\d+) contacts=(\d+) irqs=\d+/\d+/\d+ hid_rep=(\d+)\)',re.M)
TIMING=re.compile(r'^\[k70-input-us\] path=([01]) n=(\d+) sum=(\d+) peak=(\d+) bins=([0-9,]+) consistent=1\s*$',re.M)
STOP=re.compile(rb'panic\(cpu|ppaanniicc\(\(|K70 CLEAN REBOOT|initial demand write failed|SMMU fault|reloading after unclean unmount|thermal_lvl: .*?level=[2-9] |battery\(st=4 .*?temp=(?:4[2-9]|[5-9][0-9])\d\d')
def lag(blob,k):
    rows=[(int(n),int(total),list(map(int,bins.split(',')))) for p,n,total,peak,bins in TIMING.findall(blob) if int(p)==k]
    if len(rows)<2:return None
    if any(len(b)!=9 or sum(b)!=n for n,t,b in rows):return None
    for (a,u,p),(b,v,q) in zip(rows,rows[1:]):
        if a>b or u>v or any(i>j for i,j in zip(p,q)):return None
    a,t,p=rows[0];b,v,q=rows[-1]
    return dict(n=b-a,mean_us=round((v-t)/(b-a),2) if b>a else None,bins=[j-i for i,j in zip(p,q)])
def snapshots(blob):
    out=[]
    for line in blob.splitlines():
        if not line.startswith('[k70-m6] sensors(st=6 '):continue
        row=re.findall(r'\b(acc|gyro|als|prox|mag)\(n=(\d+) (-?[\d,\-]+)\)',line)
        if [x[0] for x in row]!=['acc','gyro','als','prox','mag']:continue
        out.append([int(y[1]) for y in row])
    if len(out)<2 or any(a>b for stream in zip(*out) for a,b in zip(stream,stream[1:])):return None
    return dict(observations=len(out),sample_counter_deltas=[b-a for a,b in zip(out[0],out[-1])])
def analyze(data,mode):
    text=data.decode(errors='replace')
    health=parse(text)
    result=dict(mode=mode,sha256=hashlib.sha256(data).hexdigest(),ui_faults=health['ui_fault_lines'],
                panic=health['panic_seen'],thermal=sorted(set(map(int,re.findall(r'thermal_lvl: .*?level=(\d+)',text)))),
                action_confirmed=None,display_latency=None,clock='host monotonic nanoseconds')
    if mode=='motion':result['snapshots']=snapshots(text)
    if mode in ('idle','touch'):
        # Exclude the pre-reset warmup. A second reset or a broken block invalidates the calculation.
        pos=text.find('[k70-origin]')
        require(pos>=0 and text.count('[k70-origin]')==1,'missing or repeated origin')
        result['window']=trace(text[pos:])
        touch=[list(map(int,m)) for m in TOUCH.findall(text)]
        result['input_snapshots']=len(touch)
        if len(touch)>=2 and not any(row[0] for row in touch) and all(a[k]<=b[k] for a,b in zip(touch,touch[1:]) for k in (1,2,4)):
            result['controller_frames'],result['valid_frames'],result['hid_reports']=[touch[-1][k]-touch[0][k] for k in (1,2,4)]
        result['spi_read_to_hid']=lag(text,0)
        result['irq_to_hid']=lag(text,1)
    return result
def capture(mode,label):
    require(mode in ('idle','touch','motion','charger'),'unknown mode')
    require(re.fullmatch('[a-z0-9][a-z0-9-]{2,45}',label) is not None,'bad label')
    root=REPORT/('owner-'+label);root.mkdir(mode=0o700)
    buffer=bytearray()
    with (root/'events.jsonl').open('x') as events,(root/'raw.log').open('xb') as log:
        def note(event):
            print(json.dumps([now(),time.monotonic_ns(),len(buffer),event]),file=events,flush=True)
        def receive(seconds):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                if not select.select([fd],[],[],max(0,end-time.monotonic()))[0]:continue
                try:x=os.read(fd,32768)
                except BlockingIOError:continue
                require(x and len(buffer)+len(x)<8*1024*1024,'CDC dropped or limit')
                log.write(x);log.flush();buffer.extend(x);note('rx')
                if STOP.search(buffer[-len(x)-250:]):note('safety_stop');raise RuntimeError('safety stop')
        def send(command,delay):
            require(command in ('ping','m1','m2','m2reset','m2times','m2fps','m3','m6','procs','chglog'),'unsupported request')
            data=(command+'\n').encode();note(command)
            require(os.write(fd,data)==len(data),'short command')
            receive(delay)
        fd=cdc(4)
        try:
            receive(.7);n=len(buffer);send('ping',1)
            require(b'pong K70DBG004' in buffer[n:],'unverified CDC')
            send('m3',.45);send('procs',.55)
            if mode=='charger':send('chglog',7)
            else:
                if mode=='motion':send('m6',.4)
                else:
                    send('m1',.4);send('m2',.5);n=len(buffer);send('m2reset',.2)
                    require(b'[k70-origin]' in buffer[n:] and b'[k70-m2fps] reset' in buffer[n:],'counter reset incomplete')
                note('interval_start');print('begin',mode,now(),flush=True)
                t=time.monotonic()
                period=.1 if mode=='motion' else .6
                for i in range(150 if mode=='motion' else 25):
                    receive(max(0,t+period*i-time.monotonic()))
                    send('m6' if mode=='motion' else 'm2times',period*.72)
                    if i%10==4 and mode!='motion':send('m1',.07)
                receive(max(0,t+15-time.monotonic()));note('interval_end')
                print('end',round(time.monotonic()-t,3),now(),flush=True)
                if mode=='motion':send('m6',.35)
                else:
                    send('m2times',.42);send('m2fps',.55);send('m1',.45);send('m2',.45)
            send('m3',.4);send('procs',.55)
            n=len(buffer);send('ping',1.2);require(b'pong K70DBG004' in buffer[n:],'no final response')
            note('end')
        finally:os.close(fd)
    result=analyze(bytes(buffer),mode)
    with (root/'measurements.json').open('x') as f:json.dump(result,f,indent=2)
    print(root.name,'verified two fresh pings',len(buffer),'B')
    return 0
if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit('mode and unique tag required')
    sys.exit(locked_main(lambda:capture(*sys.argv[1:])))
