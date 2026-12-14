"""Independent cross-family incident review using the existing frozen motion screen."""
from collections import Counter
from .phase81_review import difference
from .phase81_gate import recurrence
from .phase73_audit import scan
from .phase81_bundle import OUT,demand
from .common import read,write
from .multiscale_audit import sha


def evaluate(folder):
    package=read(next(folder.glob('packages/*.json')))['layout']
    seed=package['seed']
    portals={x['id']:x['kind'] for x in package['portals']}
    gate=read(folder/'result.json')['mechanism_gate']
    evt=[]
    counts=Counter()
    for f in sorted(folder.glob('attempts/*/case_evidence.json')):
        info=read(f)
        m=info['metrics']
        rec=scan(f.with_name('result.json'),gate['episode_hashes'][info['case']])
        counts.update(episodes=1,frames=rec['frames'],contact=rec['contacts'],
                      overlong=len(rec['flags']),warnings=len(m['navigation_warnings']),
                      violations=len(m['door_violations']),wall=sum(len(v) for v in m['wall_interior_frames'].values()))
        for flag in rec['flags']:
            evt.append(dict(case=info['case'],gate=flag['nav']['smashing'],step=flag['step'],
                            recurrence=recurrence(flag,portals),motion=flag['motion'],
                            radial_cos=flag['radial_cos'],active=flag['active_target_delta']))
    return dict(seed=seed,shape=folder.name,passed=gate['passed'],observations=counts,overlong=evt,
                raster=difference(folder),certificate=sha(folder/'result_certificate.json'))


def audit():
    paths=sorted(OUT.glob('e/*/layouts/*'))
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(max_workers=5) as pool:
        sample={p.parents[1].name:r for p,r in zip(paths,pool.map(evaluate,paths))}
    groups={}
    for row in sample.values():
        group=groups.setdefault(str(row['seed'])+('/pass' if row['passed'] else '/block'),Counter())
        group.update(row['observations'])
        group.update(layouts=1,raster_changed=int(bool(row['raster'])))
    print(groups,flush=True)
    write(OUT/f'risk_{len(paths)}.json',dict(groups=groups,sample=sample))


if __name__=='__main__':
    audit()
