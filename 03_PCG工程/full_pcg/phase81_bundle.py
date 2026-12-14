"""Portable G8 audit. No engines, experiment writer or dependency on the Viewer."""
import gzip
import json
from hashlib import sha256
from .common import ROOT, read, digest
from .phase73_bundle import independent

OUT=ROOT.parent/'04_PCG实验输出/runs/phase81_g8_paired_v1'


def demand(ok, msg):
    if not ok:
        raise ValueError(msg)


def pack(path, data):
    encoded=gzip.compress(json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode(),
                          compresslevel=6,mtime=0)
    tmp=path.with_suffix('.tmp')
    tmp.write_bytes(encoded)
    tmp.replace(path)
    return sha256(encoded).hexdigest()


def unpack(path, expected):
    data=path.read_bytes()
    demand(sha256(data).hexdigest()==expected,'bundle hash mismatch '+path.name)
    return json.loads(gzip.decompress(data))


def validate(batch, archive, spec, seed, arm, gen, prior):
    demand(batch['generation']==gen and batch['synthetic'] is False and
           len(batch['requests'])==8,'incomplete batch')
    if gen:
        demand(batch['previous']==prior and sum(r['branch']=='focus' for r in batch['requests'])==6,
               'prior state or allocation differs')
    else:
        demand(digest(batch['requests'])==spec['initial_hash'],'G0 differs')
    born={}
    for slot,r in enumerate(batch['requests']):
        i=r['id']
        demand(i not in archive and i not in born,'duplicate occurrence')
        if gen:
            p,=r['parents']
            demand(i==f'{arm}-{gen}-{slot:02}' and r['seed']==int(seed)
                   and r['random_key']==f'{seed}:{gen}:{slot}'
                   and archive[p]['status']=='COMPLETE_DRAFT'
                   and archive[p]['layout_hash']==r['parent_layout_hash'],'invalid parent or random key')
            detail=r['detail']
            s=spec['schedule'][seed][arm][gen-1][slot]
            pool=spec['config']['operator_pools'][s]
            demand(detail['planned_scale']==s and detail['planned_operator'] in pool and
                   detail['actual_operator'] in pool+[None] and 0<=detail['attempts']<=8,'incorrect scale')
            if r['layout_hash']:
                proof=r['proof']
                demand(proof['episodes']==12 and proof['status']==r['status'] and
                       proof['certificate']==r['cost']['certificate'] and
                       proof['gate']==(r['status']!='MECHANISM_INVALID'),'uncertified result')
                if not proof['gate']:
                    demand(r['review']['certificate']==proof['certificate'] and not r['scores'],'bad rejection')
            else:
                demand(r['status']=='INVALID','missing geometry')
        born[i]=r
    archive.update(born)
    demand(len(set(batch['survivors']))==8,'survivor count')
    live=[archive[k] for k in batch['survivors']]
    for name,scope in [('current',live),('cumulative',archive.values())]:
        front,hv=independent(scope)
        demand(batch[name+'_pareto']==front and abs(batch[name+'_hv']-hv)<1e-10,'HV/front drift')


def check(path=OUT, with_summary=True):
    spec=read(path/'registration.json')
    done=read(path/'completed.json')
    index=read(path/'bundle.json')
    demand(done['registration']==sha256((path/'registration.json').read_bytes()).hexdigest()
           ==index['registration'] and index['completed']==digest(done),'registration mismatch')
    plans,searches=[unpack(path/(k+'.json.gz'),index[k]) for k in ['plans','generations']]
    for key,layout in plans.items():
        demand(key==layout['layout_hash']==digest({k:v for k,v in layout.items() if k!='layout_hash'}),
               'changed floor plan')
    summary=read(path/'summary.json') if with_summary else None
    used=dict(new=0,godot=0,depthmap=0)
    owners={}
    demand(len(done['receipts'])==36 and len(spec['schedule'])==2,'not four G8 runs')
    for seed,schedule in spec['schedule'].items():
        for arm in schedule:
            records={}
            prior=None
            group=summary['pairs'][seed]['groups'][arm] if with_summary else None
            for g in range(9):
                batch=searches[seed][arm][g]
                rel=f'{seed}/{arm}/generation_{g:02}.json'
                raw=json.dumps(batch,ensure_ascii=False,indent=2)
                demand(done['receipts'][rel] in [sha256(raw.replace('\n',eol).encode()).hexdigest()
                                                 for eol in ('\r\n','\n')],'receipt mismatch '+rel)
                validate(batch,records,spec,seed,arm,g,prior)
                prior=digest(batch)
                for r in batch['requests']:
                    key=r['layout_hash']
                    if key:
                        demand(key in plans,'missing plan')
                    if key and g:
                        name=seed+'-'+r['id']
                        owner=owners.setdefault(key,'phase73' if r['owner']=='phase73' else name)
                        demand(r['owner']==owner and r['cached']==(owner!=name),'cache identity')
                        if not r['cached']:
                            used['new']+=1
                            for k in ['godot','depthmap']:
                                used[k]+=r['cost'][k]
                    if group:
                        n=group['nodes'][r['id']]
                        demand(all(n[k]==v for k,v in r.items() if k!='genome') and
                               (not key or n['genome_hash']==digest(r['genome'])),'display drift')
                if g:
                    demand(batch['ledger']==used,'budget drift')
                if group:
                    a=group['generations'][g]
                    demand(a['front']==batch['cumulative_pareto'] and a['survivors']==batch['survivors']
                           and a['cumulative_hv']==batch['cumulative_hv'],'front drift')
    demand(used==done['ledger'] and used['new']<=256 and used['godot']<=3072 and used['depthmap']<=2560,
           'budget differs')
    return summary,plans


def build(path=OUT):
    from .phase81 import OLD, sha, realize as certified_source
    done=read(path/'completed.json')
    data,plans={},{}
    for rel,expected in done['receipts'].items():
        seed,arm,_=rel.split('/')
        file=path/rel
        demand(sha(file)==expected,'generation changed')
        batch=read(file)
        data.setdefault(seed,{}).setdefault(arm,[]).append(batch)
        for row in batch['requests']:
            key=row['layout_hash']
            if not key or key in plans:
                continue
            if batch['generation']:
                base=OLD if row['owner']=='phase73' else path/'e'/row['owner']
                parent=base/'layouts'/key
                cert=parent/'result_certificate.json'
                demand(sha(cert)==row['proof']['certificate'],'changed certificate')
                packet=read(parent/'packages'/f'{key}.json')
            else:
                packet=certified_source(row['genome'])
            demand(packet['package_hash']==row['package_hash'],'package hash mismatch')
            plans[key]=packet['layout']
    for pair in data.values():
        for batches in pair.values():
            batches.sort(key=lambda b:b['generation'])
    from .common import write
    write(path/'bundle.json',dict(registration=done['registration'],completed=digest(done),
          generations=pack(path/'generations.json.gz',data),plans=pack(path/'plans.json.gz',plans)))
    check(path,False)
    print('Verified 36 generations',len(plans),done['ledger'])


if __name__=='__main__':
    import sys
    if '--build' in sys.argv:
        build()
    else:
        check()
        print('Paired search receipts, genealogy, Pareto sets and HV verified.')
