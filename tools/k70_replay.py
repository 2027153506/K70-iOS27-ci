"""Offline, run-scoped audit. Produces a new file only; never starts a device trial."""
from pathlib import Path
from k70_evidence import parse
import hashlib,sys,json
R=Path(__file__).resolve().parents[1]/'reports'
def load(path):
    return json.loads(path.read_bytes()) if path.is_file() else {}
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def link_sessions(rows):
    # A handover can have its own console tail and after snapshot, but shares
    # the preceding boot. Keep evidence in its own row and never synthesize
    # a boot or copy one run's results into another.
    rows.sort(key=lambda x:(x['time'] or '',bool(x.get('continuation_of')),x['tag']))
    bytag={row['tag']:row for row in rows}
    if len(bytag)!=len(rows):raise ValueError('duplicate report name')
    for n,row in enumerate(rows):
        parent=row.get('continuation_of')
        if not parent:continue
        p=bytag.get(parent)
        if (not n or p is not rows[n-1] or not row.get('image') or p.get('image')!=row['image']
            or row.get('time')!=p.get('time') or not row.get('time') or p.get('continuation_of')
            or not p.get('running_at_capture') or p.get('after') or p.get('closed_by')):
            raise ValueError('unmatched continuation evidence')
        p['closed_by']=row['tag']
    for n,row in enumerate(rows):
        nxtidx=n+1+int('closed_by' in row)
        nxt=rows[nxtidx] if nxtidx<len(rows) else None
        if row['tag']=='cand-final-reg-r1':nxt=None
        row['next_log']=(nxt['tag'] if nxt else ('cand-final-interactive' if row['tag']=='cand-final-reg-r1' else None))
        next_apfs=nxt.get('boot-dmesg',{}).get('apfs',nxt.get('apfs',{})) if nxt else {}
        row['next_mount']='dirty' if next_apfs.get('dirty') else 'flag' if next_apfs.get('mount') else 'unknown'
    return rows

def audit():
    baseline=load(R/'full-phone-baseline.json')
    all_runs=[]
    for boot in R.glob('full-*-boot.json'):
        b=load(boot)
        tag=boot.name[5:-10]
        if not tag.startswith(('fix-','diag-','bench-','cand-','r2-')):continue
        def path(s):return R/f'full-{tag}-{s}'
        log=path('xnu-dmesg.log')
        if not log.exists():log=path('interactive.log')
        if not log.exists():log=path('live.log')
        text=log.read_bytes().decode('utf8','replace') if log.is_file() else ''
        ss=load(path('summary.json'))
        before=load(path('before.json'));after=load(path('after.json'))
        row=dict(tag=tag,time=before.get('time',b.get('requested_bootloader_at')),image=b.get('image_sha256'),log=log.name if text else None,
                 sha256=digest(log) if text else None,summary_matches=(ss.get('image_sha256')==b.get('image_sha256')) if ss else None)
        row['running_at_capture']=bool(ss and ss.get('running'))
        if b.get('new_boot') is False:
            prev=b.get('previous','')
            if not prev or b.get('source')!='full-'+prev+'-boot.json' or not row['summary_matches']:
                raise ValueError('invalid reference to existing boot')
            row['continuation_of']=prev
        for label,shot in [('before',before),('after',after)]:
            if not shot:row[label]=None;continue
            row[label]=dict(parts=sum(shot['boot_partition_hashes'].get(k)==v for k,v in baseline['boot_partition_hashes'].items()),
                gpt=all(shot['gpt_post_repartition'][k][h]==baseline['gpt_post_repartition'][k][h] for k in ('sda','sde') for h in ('header_sha256','entries_sha256')),
                geometry=all(shot['storage_partitions'][k][h]==baseline['storage_partitions'][k][h] for k in ('userdata','unixnu') for h in ('start_512','size_512','dev','bytes')),slot=shot['identity']['slot_suffix'],
                temp_dc=shot.get('battery_temp_deci_c'))
        if tag.startswith('r2-') and ss.get('segments'):
            fragments=[]
            for i,(name,expected) in enumerate(ss['segments']):
                if Path(name).name!=name or '..' in name:raise ValueError('invalid segment')
                f=log if not i else R/tag.rsplit('-',1)[0]/name
                if f.name!=name or digest(f)!=expected:raise ValueError('wrong data source')
                if i:fragments.append('\n[CDC GAP '+name+']\n')
                fragments.append(f.read_bytes().decode('utf8','replace'))
            text=''.join(fragments);row['coverage']=ss.get('coverage');row['segments']=ss['segments']
        if text:
            try: row.update(parse(text,tag,b.get('kernel_args','')))
            except ValueError as e:row['rejected']=str(e)
        if tag=='fix-d4-live':
            for frag in ('boot-dmesg','clean-exit'):
                f=path(frag+'.log')
                if f.is_file():row[frag]={'sha256':digest(f),'apfs':parse(f.read_bytes().decode('utf8','replace'),tag)['apfs']}
        all_runs.append(row)
    return link_sessions(all_runs)
if __name__=='__main__':
    entries=audit()
    with open(sys.argv[1],'x') as fp:json.dump(entries,fp,indent=2)
    for r in entries:
        a=r.get('apfs',{})
        print(r['tag'],a.get('dirty','-'),a.get('closed'),r.get('panic_line','-'),r.get('bench_launched'),r.get('bench_complete'),
              r.get('after'),r.get('rejected',''),r['next_mount'])
