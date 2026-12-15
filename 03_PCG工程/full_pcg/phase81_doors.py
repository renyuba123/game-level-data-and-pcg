"""Offline check for overlapping temporary passage intervals. Does not alter the gate."""
from collections import Counter
import json
from .phase73_run import OUT as OLD,MultiscaleArchive,sha
from .phase81_bundle import OUT,demand
from .common import read,write


def overlaps(events):
    prior=None
    opened=set()
    rows=[]
    for event in events:
        gate=event['data'].get('id')
        step=event['step']
        if event['kind']=='portal_open':
            opened.add(gate)
        if event['kind']=='squeeze_end':
            if prior:
                last,when=prior
                if last!=gate and last not in opened and step-when<=90:
                    rows.append(dict(first=last,second=gate,start=when,replaced=step))
            prior=gate,step
    return rows


def audit():
    files={}
    for path,_,expected,_ in MultiscaleArchive().battle_index().values():
        files[expected]=(path,'history')
    for root,label in [(OLD,'G3'),(OUT/'e','G8')]:
        for folder in sorted(root.glob(('*' if label=='G8' else '.')+'/layouts/*')):
            header=read(folder/'result.json')
            gate=header['mechanism_gate']
            for receipt in folder.glob('attempts/*/case_evidence.json'):
                info=read(receipt)
                demand(info['sha256']==gate['episode_hashes'][info['case']],'episode hash')
                files[info['sha256']]=(receipt.with_name('result.json'),label+('/passed' if gate['passed'] else '/blocked'))
    counts=Counter()
    rows=[]
    for expected,(path,label) in files.items():
        demand(sha(path)==expected,'changed episode')
        with path.open('rb') as stream:
            data=stream.read(400000)
        raw=data.split(b'"events":',1)[1].split(b',"frames":',1)[0]
        events=json.loads(raw)
        counts[label]+=1
        for x in overlaps(events):
            rows.append(x|dict(scope=label,episode=expected,path=str(path.relative_to(OUT.parents[1]))))
    print(counts,Counter(x['scope'] for x in rows))
    write(OUT/'door_screen_g4.json',dict(counts=counts,overlaps=rows))


if __name__=='__main__':
    audit()
