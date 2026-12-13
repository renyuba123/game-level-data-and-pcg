"""Read-only recomputation of committed Nav4 layouts, no external launches."""
import argparse
from .common import ROOT, digest, read, write
from .phase73_run import OUT, MultiscaleArchive
from .phase73_integrity import certified, decision
from .multiscale_audit import sha
from .shell_genome_v2 import realize
from combat_pcg.contracts import require
from learning_pcg.pcgrl.v2 import multiscale_nav4 as backend


def verify(row, root=OUT, adjudicate=decision):
    key = row['layout_hash']
    folder = root/'layouts'/key
    protocol_path = folder/'evaluation_protocol.json'
    protocol = read(protocol_path)
    packet = realize(row['genome'])
    require(digest(read(folder/'packages'/f'{key}.json'))==digest(packet)
            and packet['package_hash']==row['package_hash'] and packet['layout_hash']==key,
            'genome, layout or package differs')
    expected = certified(folder, protocol)
    verdict = adjudicate(root,key,expected)
    require(all(verdict[k]==row.get(k) for k in verdict), 'request differs from receipt')
    attempts = {read(f)['kind']:f.parent for f in folder.glob('attempts/*/launch.json')
                if (f.parent/'result.json').exists()}
    raw, checks = [], {}
    for pair in protocol['pairs']:
        run = attempts[pair['id']]
        path = run/'result.json'
        episode = read(path)
        spec = read(run/'request.json')
        input_path = folder/'inputs'/key/(pair['case']['id']+'.json')
        require(pair['inputs_sha256']==sha(input_path) and spec['replay']==str(input_path),
                'input differs')
        proof = backend.nav4.check_case(protocol,pair,path,spec['cache_key'],
                    reference=read(input_path) | {'events':episode['events'][:1]},packet=packet)
        require(read(run/'case_evidence.json')==proof,'raw episode proof differs')
        checks[pair['id']] = (path,proof)
        raw.append(episode | {'case':pair['case']})
    gate = backend.nav4.layout_gate(key,protocol['pairs'],checks)
    require(expected['mechanism_gate']==gate,'gate differs')
    if gate['passed']:
        recipe = dict(backend=protocol['backend'],layout_scale=protocol['case_parameters']['layout_scale'],
                      layout_hash=key, package_hash=packet['package_hash'], combat=raw[0]['combat'],
                      cases={name.split('/')[-1]:proof['sha256'] for name,(_,proof) in checks.items()})
        score = backend.scoring.calculate(packet,folder/'space'/key/'comparison.json',raw,recipe,sha(protocol_path))
        minimum = protocol['case_parameters']['minimum_winning_routes']
        summary = backend.scoring.score_view(score,raw,minimum)
        if summary['wins']<minimum:
            summary['axes'] = summary['axes'] | {'D':None}
            summary['complete_axes'] = False
        require(summary == read(folder/'scoring'/key/'summary.json') and summary['axes']==row['scores']
                and summary['Q']==row['Q'],'recomputed scores differ')
    return dict(status=row['status'],certificate=sha(folder/'result_certificate.json'),episodes=len(raw),
                gate=gate['passed'],scores_recomputed=gate['passed'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--arm',required=True,choices=list('ABC'))
    arm = parser.parse_args().arm
    backend.frozen_base(read(ROOT/'configs/phase72_multiscale_nav4.json'))
    require(sha(MultiscaleArchive().trial/'evaluation_protocol.json')==read(OUT/'registration.json')['source_protocol_hash'],
            'source changed')
    results = {}
    for i in range(1,4):
        batch = read(OUT/arm/f'generation_{i:02}.json')
        for r in batch['requests']:
            if r.get('layout_hash'):
                results[r['id']] = verify(r)
                print(r['id'],r['status'],flush=True)
    write(OUT/f'verified_{arm}.json',results)


if __name__=='__main__':
    main()
