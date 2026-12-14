"""Export portable certificates and review receipts without raw frames or engine paths."""
from hashlib import sha256
from collections import Counter
from .common import read,write
from .phase81_bundle import OUT,pack,unpack,demand


def check_receipts():
    index=read(OUT/'evidence.json')
    bundle=unpack(OUT/'certificates.json.gz',index['sha256'])
    generations=unpack(OUT/'generations.json.gz',read(OUT/'bundle.json')['generations'])
    seen=set()
    for seed,pair in generations.items():
        for arm,batches in pair.items():
            for batch in batches[1:]:
                for row in batch['requests']:
                    k=row['layout_hash']
                    if not k:
                        continue
                    cert=bundle['certificates'][k]
                    raw=cert['raw'].encode('utf8')
                    demand(sha256(raw).hexdigest()==row['proof']['certificate'],'certificate changed')
                    import json
                    files=json.loads(raw)['files']
                    battles=[name for name in files if name.startswith('attempts/') and name.endswith('/result.json')]
                    demand(len(battles)==12 and all(files[name] in cert['episodes'].values() for name in battles),
                           'episode coverage changed')
                    demand(cert['passed']==row['proof']['gate'],'verdict changed')
                    if row['status']=='MECHANISM_INVALID':
                        demand(not row.get('scores') and not row.get('Q') and cert['findings'],'unjustified score')
                    seen.add(k)
    demand(seen==set(bundle['certificates']),'orphan receipt')
    return index


def build():
    generations=unpack(OUT/'generations.json.gz',read(OUT/'bundle.json')['generations'])
    docs={p.relative_to(OUT).as_posix():read(p) for pattern in [
        'review*.json','risk_*.json','door_screen_g4.json','incidents/*.json','clearances/*.json','contact/*.json']
          for p in sorted(OUT.glob(pattern))}
    logs={p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.glob('run*.*'))}
    certs={}
    for seed,pair in generations.items():
        for arm,batches in pair.items():
            for batch in batches[1:]:
                for r in batch['requests']:
                    key=r['layout_hash']
                    if not key or key in certs:
                        continue
                    base=OUT.parent/'phase73_coarse_v1' if r['owner']=='phase73' else OUT/'e'/r['owner']
                    path=base/'layouts'/key
                    raw=(path/'result_certificate.json').read_bytes()
                    result=read(path/'result.json')
                    g=result['mechanism_gate']
                    certs[key]=dict(raw=raw.decode('utf8'),episodes=g['episode_hashes'],passed=g['passed'],
                                    findings=g['findings'],owner=r['owner'])
    # Git normalizes Python text to LF. Keep the exact original line endings of signed sources.
    from .common import ROOT
    spec=read(OUT/'registration.json')
    paths=[ROOT/'full_pcg'/f for f in spec['code']]
    paths.extend(p for p in (ROOT/'full_pcg').glob('phase81_*.py')
                 if p.stem.split('_')[-1] not in ('analysis','bundle','learning','receipts'))
    paths.append(ROOT/'reports/combat_v3/PHASE81_G8_PAIRED_PROTOCOL.md')
    formats={}
    for file in sorted(set(paths)):
        body=file.read_bytes()
        formats[file.relative_to(ROOT).as_posix()]=dict(sha256=sha256(body).hexdigest(),
                    crlf=[i for i,line in enumerate(body.splitlines(keepends=True)) if line.endswith(b'\r\n')])
    data=dict(certificates=certs,reviews=docs,local_log_sha256=logs,original_source_bytes=formats)
    h=pack(OUT/'certificates.json.gz',data)
    write(OUT/'evidence.json',dict(sha256=h,distinct=len(certs),reviews=len(docs),
             passed=sum(r['passed'] for r in certs.values()),blocked=sum(not r['passed'] for r in certs.values()),
             findings=dict(Counter(x for r in certs.values() for v in r['findings'].values() for x in v))))


if __name__=='__main__':
    import sys
    if '--build' in sys.argv:
        build()
    print(check_receipts())
