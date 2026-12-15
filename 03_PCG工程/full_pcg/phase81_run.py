"""Resume the registered four runs after the independently verified two-cycle rejection."""
import argparse
from collections import Counter
from math import dist
from .phase81_finish import OUT,engine,verdict,certify,resume
from .common import read,digest
from combat_pcg.contracts import require

TARGET='6f6f6fb46ef36c60ff23a52d7dfcce0bd9955718ee1c4a966d66ac149ab789af'


def inspect(base,key,result):
    if key!=TARGET:
        return verdict(base,key,result)
    gate=result['mechanism_gate']
    case=key+'/supply_3'
    folder=base/'layouts'/key
    path=folder/'attempts/12/result.json'
    require(result['status']=='ERROR' and result['scores'] is None and
            gate['findings']=={case:['outside_range_waypoint_oscillation']}
            and gate['episode_hashes'][case]==engine.sha(path),'unreviewed issue')
    track=read(path)['navigation'][1500:]
    kinds=dict(Counter(t['selection']['reason'] for t in track))
    require(kinds==dict(native_fallback=4650,clear_sweep=4650) and not any(t['collisions'] for t in track)
            and all(x['boss_after']==y['boss_after'] for x,y in zip(track,track[2:])),'not the observed cycle')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=dict(layout=key,gate=digest(gate),
         certificate=engine.sha(folder/'result_certificate.json'),schema='phase81-cycle-rejection/1',
         episode=engine.sha(path),choices=kinds,net_m=dist(track[0]['boss_after'],track[-1]['boss_after']),
         cumulative_m=sum(t['motion_m'] for t in track),cycle=track[-2:]))


engine.adjudicate=inspect


def audit():
    flags=[]
    n=0
    for p in OUT.glob('e/*/layouts/*/result.json'):
        g=read(p)['mechanism_gate']
        n+=len(g['episode_hashes'])
        flags.extend(i for i,v in g['findings'].items() if 'outside_range_waypoint_oscillation' in v)
    require(n==208*12 and flags==[TARGET+'/supply_3'],'unexpected extent')
    folder=OUT/'e/7212028-C-6-00'
    rec=inspect(folder,TARGET,read(folder/'layouts'/TARGET/'result.json'))
    engine.lockfile(OUT/'review10.json',dict(previous=engine.sha(OUT/'review09.json'),episodes=n,
          flags=flags,rejected=rec,code=engine.sha(engine.ROOT/'full_pcg/phase81_run.py'),
          error=engine.sha(OUT/'run14.err')))
    print(n,flags,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['resume','audit'])
    args=parser.parse_args()
    if args.action=='audit':
        audit()
    else:
        require(read(OUT/'review10.json')['code']==engine.sha(engine.ROOT/'full_pcg/phase81_run.py'),'changed review')
        certify()
        resume()
