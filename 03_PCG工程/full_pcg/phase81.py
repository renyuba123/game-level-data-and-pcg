"""Paired search driver. Search state is private to one seed and arm.
Each concurrent job has its own process, backend.OUT and fixed spending envelope.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random
from time import perf_counter, time
import subprocess

from combat_pcg.contracts import require
from .common import ROOT, read, write, digest
from .phase73_run import (cohort, verify_initial, writer_lock, OUT as OLD,
    GODOT, find_engine, MultiscaleArchive, CONSTRAINT_ARCHIVE, sha, schedules, focused_pool,
    focused_slots, sampling_pool, select, pareto, layout_signature, realize, dispatch)
from .phase73_bundle import independent
from .phase73_nav4 import Nav4Evaluator, backend
from .phase73_verify import verify
from .phase73_report import costs, volume
from .constrained_shell import OPS, applicability
from .phase81_gate import adjudicate

CONFIG = ROOT/'configs/phase81_g8_paired.json'


def output(cfg):
    path = (ROOT/cfg['output_root']/cfg['run_id']).resolve()
    require(path.is_relative_to(OLD.parent) and path.parent == OLD.parent and path != OLD,
            'choose a new run within the runs directory')
    return path


def plan(cfg):
    seeds, arms = cfg['seeds'],cfg['arms']
    count = len(seeds)*len(arms)*cfg['generations']*cfg['offspring_per_generation']
    require(len(set(seeds))==len(seeds) and len(set(arms))==len(arms)
            and set(arms)<=set('BC') and 0<count<=cfg['max_new_offspring_requests']<=256
            and 0<cfg['max_independent_layouts']<=256 and cfg['max_godot_episodes']<=3072
            and cfg['max_depthmap_calls']<=2560 and cfg['attempt_limit']==8
            and 0<cfg['population']<=len(cfg['initial_nodes']) and not cfg['formal_admission'],
            'invalid run or limits')
    result={}
    for seed in seeds:
        table=schedules(cfg | {'optimizer_seed':seed, 'population':cfg['offspring_per_generation']})
        require(Counter(sum(table['B'],[]))==Counter(sum(table['C'],[])), 'unpaired quotas')
        result[str(seed)]={arm:table[arm] for arm in arms}
    return result


def lockfile(path, value):
    if path.exists():
        require(digest(read(path))==digest(value),f'archive mismatch: {path}')
    else:
        write(path,value)


def fingerprint(cfg):
    old=read(OLD/'registration.json')
    for field in ('combat_protocol','operator_pools','initial_nodes'):
        require(cfg[field]==old['config'][field],field+' differs')
    files=list(old['code'])+['single_parent/operators.py','single_parent/sampling.py','coarse_schedule.py',
        'phase73_integrity.py','phase73_engine.py','phase73_preflight.py','phase73_verify.py','phase73_report.py','phase73_bundle.py',
        'phase81.py','phase81_gate.py','phase73_audit.py','shell_genome.py','shell_layout.py',
        'godot_export.py','multiscale_audit.py','multiscale_verify.py','common.py']
    code={f:sha(ROOT/'full_pcg'/f) for f in files}
    case_path=MultiscaleArchive().trial/'evaluation_protocol.json'
    require(sha(case_path)==old['source_protocol_hash'] and
            sha(ROOT/'learning_pcg/pcgrl/v2/multiscale_nav4.py')==old['backend_sha256'],'backend changed')
    base=backend.frozen_base(read(ROOT/'configs/phase72_multiscale_nav4.json'))
    require(sha(find_engine(GODOT))==base['godot_sha256'] and
            sha(backend.DEPTHMAP)==read(case_path)['depthmap_sha256'],'engine changed')
    return dict(config=cfg,config_digest=digest(cfg),code=code,schedule=plan(cfg),
                constraints=sha(CONSTRAINT_ARCHIVE/'registration.json'),source=sha(case_path),
                baseline=sha(OLD/'registration.json'),reference=sha(OLD/'diagnosis/screen_684.json'),
                backend=old['backend_sha256'],godot=base['godot_sha256'],depthmap=sha(backend.DEPTHMAP),
                cases=[p['case'] for p in base['pairs'] if p['node']=='root-01.1'])


def register(cfg):
    folder=output(cfg)
    require(not (folder/'registration.json').exists(),'already registered')
    meta=fingerprint(cfg)
    verify_initial()
    initial,_=cohort()
    require(digest(initial)==digest(read(OLD/'B/generation_00.json')['requests']),'G0 changed')
    meta.update(initial_hash=digest(initial),initial=[r['layout_hash'] for r in initial],
                commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                registered=time(),proposal_doc=sha(ROOT/'reports/combat_v3/PHASE81_G8_PAIRED_PROTOCOL.md'))
    lockfile(folder/'initial.json',initial)
    lockfile(folder/'registration.json',meta)
    print('REGISTERED',sha(folder/'registration.json'),meta['commit'],flush=True)


def parents(cfg, seed, gen, records, live, arm, scales):
    pool=sampling_pool(records.values())
    focus=focused_pool(records,[records[i] for i in live],pool)
    ids={p['id'] for p in focus}
    outside=[p for p in pool if p['id'] not in ids]
    slots=focused_slots(dict(optimizer_seed=seed,population=len(scales)),gen)
    for slot,scale in enumerate(scales):
        preferred=focus if slot in slots else outside
        candidates=preferred or pool
        key=f'{seed}:{gen}:{slot}'
        rng=Random(key)
        pick=rng.choices(candidates, weights=[p['weight'] for p in candidates],k=1)[0]
        op=rng.choice(cfg['operator_pools'][scale])
        yield dict(id=f'{arm}-{gen}-{slot:02}',parents=[pick['id']],seed=seed,random_key=key,
                   branch='focus' if slot in slots else 'explore',fallback=not preferred,
                   parent_weight=pick['weight'], parent_layout_hash=pick['layout_hash'],
                   proposal=dict(key=key,operator=op,scale=scale))


def generate(path, intent, src, used, seen, lineage, constraints):
    if path.exists():
        row=read(path)
        require(all(row[k]==v for k,v in intent.items()) and
                row['proposal_digest']==digest({k:v for k,v in row.items() if k!='proposal_digest'}),
                'altered proposal')
        return row
    marker=path.with_suffix('.started')
    require(not marker.exists(),'uncommitted geometry attempt needs review')
    path.parent.mkdir(parents=True,exist_ok=True)
    marker.touch(exist_ok=False)
    t=perf_counter()
    parent=src['genome']
    base=realize(parent)
    options={op:sorted(applicability(parent,base['layout'],op,used)) for op in OPS}
    child,packet,detail=dispatch(intent['proposal'],parent,base,constraints,seen,used,lineage)
    row=intent | dict(detail=detail,layout_hash=None,status='INVALID',available_wings=options,
                      geometry_seconds=perf_counter()-t)
    if packet and detail['status']=='valid':
        row.update(layout_hash=packet['layout_hash'],package_hash=packet['package_hash'],genome=child)
    row['proposal_digest']=digest(row)
    write(path,row)
    return row


def generation(gen,live,records,rows,size):
    require(all(i not in records and rows[i]['parents'][0] in records for i in rows),
            'same-generation parent')
    survivors=[r['id'] for r in select([records[i] for i in live]+list(rows.values()),size)] if gen else live
    records.update(rows)
    current=[records[i] for i in survivors]
    result=dict(generation=gen,requests=list(rows.values()) if gen else list(records.values()),
                survivors=survivors,synthetic=False)
    for name,scope in [('current',current),('cumulative',list(records.values()))]:
        front,hv=independent(scope)
        require(front==sorted(pareto(scope)) and abs(volume(scope)-hv)<1e-10,'HV/front disagreement')
        result[name+'_pareto']=front
        result[name+'_hv']=hv
    return result


def allocate(cfg, used, requested):
    """Reserve remaining receipts, not the full ceiling for every concurrent worker."""
    need={k:sum(max(v,u[k]) for u in requested) for k,v in [('godot',12),('depthmap',10)]}
    for k,cap in [('godot','max_godot_episodes'),('depthmap','max_depthmap_calls')]:
        require(used[k]+need[k]<=cfg[cap],k+' budget insufficient')
    require(used['new']+len(requested)<=cfg['max_independent_layouts'],'layout cap')
    spare=cfg['max_godot_episodes']-used['godot']-need['godot']
    caps=[]
    for u in requested:
        extra=min(spare,24-max(12,u["godot"]))
        caps.append(max(u['godot'],12)+extra)
        spare-=extra
    require(used['godot']+sum(caps)<=cfg['max_godot_episodes'],'resume start cap')
    return caps


def counts(folder):
    totals={}
    for engine,pattern in [('godot','attempts/*/launch.json'),('depthmap','depthmap_attempts/*.json')]:
        paths=sorted(folder.glob(pattern))
        require([read(p)['number'] for p in paths]==list(range(1,len(paths)+1)),'receipt gap')
        totals[engine]=len(paths)
    require(totals['godot']<=24 and totals['depthmap']<=10,'layout overspend')
    return totals


def evaluate(row,base,cap,cache_only):
    key=row['layout_hash']
    packet=realize(row['genome'])
    require(key==packet['layout_hash'] and row['package_hash']==packet['package_hash'],'proposal changed')
    config=read(ROOT/'configs/phase72_multiscale_nav4.json')
    evaluator=Nav4Evaluator(base,find_engine(GODOT),backend.frozen_base(config),
                            read(MultiscaleArchive().trial/'evaluation_protocol.json'),10,cap)
    started=perf_counter()
    raw=evaluator.evaluate(packet,cache_only=cache_only)
    result=adjudicate(base,key,raw)
    proof=verify(row | result,base,adjudicate)
    cost=costs(key,base)
    require(proof['certificate']==cost['certificate'] and cost['depthmap']==10,'bad cost')
    return result | dict(proof=proof,cost=cost,verification_s=perf_counter()-started)


class Evaluations:
    def __init__(self,folder,cfg,pool):
        self.folder,self.cfg,self.pool=folder,cfg,pool
        self.owners={}
        self.used=dict(godot=0,depthmap=0,new=0)
        self.seen_dirs=set()

    def batch(self,rows):
        queue=[]
        for row in rows:
            key=row['layout_hash']
            if not key:
                continue
            identity=str(row['seed'])+'-'+row['id']
            history=(OLD/'layouts'/key/'result_certificate.json').exists()
            if key not in self.owners:
                self.owners[key]='phase73' if history else identity
            owner=self.owners[key]
            fresh=owner==identity
            base=OLD if history else self.folder/'e'/owner
            target=base/'layouts'/key
            if fresh:
                self.seen_dirs.add(base)
            queue.append((row,base,fresh,counts(target) if fresh else None))
        require(set((self.folder/'e').glob('*'))<=self.seen_dirs,'unexpected evaluation directory')
        caps=iter(allocate(self.cfg,self.used,[u for _,_,f,u in queue if f]))
        jobs=[]
        for row,base,fresh,u in queue:
            key=row['layout_hash']
            row.update(owner=self.owners[key],cached=not fresh)
            future=self.pool.submit(evaluate,row,base,next(caps) if fresh else 0,not fresh)
            jobs.append((row,base,fresh,future))
        for row,base,fresh,future in jobs:
            row.update(future.result())
            if fresh:
                self.used['new']+=1
                for k in ('godot','depthmap'):
                    self.used[k]+=row['cost'][k]
            print(row['seed'],row['id'],row['status'],self.used,flush=True)
        allocate(self.cfg,self.used,[])

    def restore(self, rows):
        for row in rows:
            key=row['layout_hash']
            if not key:
                continue
            ident=str(row['seed'])+'-'+row['id']
            owner=self.owners.setdefault(key,'phase73' if row['owner']=='phase73' else ident)
            require(owner==row['owner'] and row['cached']==(owner!=ident),'cache ownership mismatch')
            base=OLD if owner=='phase73' else self.folder/'e'/owner
            target=base/'layouts'/key
            require(sha(target/'result_certificate.json')==row['proof']['certificate'],'certificate changed')
            expected=adjudicate(base,key,read(target/'result.json'))
            require(all(digest(row[k])==digest(v) for k,v in expected.items()),'altered result')
            if owner==ident:
                self.seen_dirs.add(base)
                self.used['new']+=1
                for k,v in counts(target).items():
                    require(v==row['cost'][k],'launch history changed')
                    self.used[k]+=v
        allocate(self.cfg,self.used,[])


def search(folder,cfg,seed,arm,table,initial,service):
    dest=folder/str(seed)/arm
    constraints=read(CONSTRAINT_ARCHIVE/'registration.json')
    records={r['id']:r for r in initial}
    live=list(records)[:cfg['population']]
    ancestry={i:{layout_signature(realize(r['genome'])['layout'],.02)} for i,r in records.items()}
    seen=set.union(*ancestry.values())
    directions={}
    first=generation(0,live,records,{},cfg['population'])
    lockfile(dest/'generation_00.json',first)
    previous=digest(first)
    for gen,scales in enumerate(table,1):
        path=dest/f'generation_{gen:02}.json'
        saved=read(path) if path.exists() else None
        start=dest/f'start_{gen:02}.json'
        if not start.exists():
            write(start,dict(time=time(),previous=previous))
        require(read(start)['previous']==previous,'generation chain changed')
        rows={}
        for slot,intent in enumerate(parents(cfg,seed,gen,records,live,arm,scales)):
            i=intent['id']
            pid=intent['parents'][0]
            used=directions.setdefault(intent['parent_layout_hash'],set())
            receipt=dest/'requests'/f'{gen:02}-{slot:02}.json'
            require(not saved or receipt.exists(),'missing slot')
            row=generate(receipt,intent,records[pid],used,seen,ancestry[pid],constraints)
            require(0<=row['detail']['attempts']<=cfg['attempt_limit'],'attempt cap')
            used.update(row['detail'].get('used_directions',[]))
            if row['layout_hash']:
                sig=row['detail']['signature']
                require(sig not in seen,'duplicate geometry accepted')
                seen.add(sig)
                ancestry[i]=ancestry[pid]|{sig}
            if saved:
                old=saved['requests'][slot]
                require(all(digest(old[k])==digest(v) for k,v in row.items() if k!='status'),'saved request changed')
                row=old
            rows[i]=row
        if saved:
            service.restore(rows.values())
        else:
            service.batch(rows.values())
        entry=generation(gen,live,records,rows,cfg['population'])
        entry.update(previous=previous,ledger=service.used.copy(),start=read(start)['time'],
                     end=saved['end'] if saved else time())
        lockfile(path,entry)
        live=entry['survivors']
        previous=digest(entry)
        print(seed,arm,gen,'verified' if saved else 'committed',entry['cumulative_hv'],flush=True)


def run(cfg,folder):
    meta=read(folder/'registration.json')
    require(meta['proposal_doc']==sha(ROOT/'reports/combat_v3/PHASE81_G8_PAIRED_PROTOCOL.md') and all(digest(meta[k])==digest(v) for k,v in fingerprint(cfg).items()),'registration changed')
    initial=read(folder/'initial.json')
    require(digest(initial)==meta['initial_hash'],'G0 changed')
    with ProcessPoolExecutor(max_workers=cfg['workers']) as pool:
        service=Evaluations(folder,cfg,pool)
        for seed in cfg['seeds']:
            for arm in cfg['arms']:
                search(folder,cfg,seed,arm,meta['schedule'][str(seed)][arm],initial,service)
        require(service.seen_dirs==set((folder/'e').glob('*')),'unattributed evidence')
        lockfile(folder/'completed.json',dict(registration=sha(folder/'registration.json'),
                 ledger=service.used,receipts={p.relative_to(folder).as_posix():sha(p)
                 for p in folder.glob('*/*/generation_*.json')}))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=('register','run'))
    parser.add_argument('--config',type=Path,default=CONFIG)
    args=parser.parse_args()
    cfg=read(args.config)
    folder=output(cfg)
    with writer_lock(folder):
        if args.action=='register':
            register(cfg)
        else:
            run(cfg,folder)
