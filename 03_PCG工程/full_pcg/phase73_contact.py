"""Fixed-input contact observations outside the evaluation budget."""
from .phase73_run import OUT, GODOT
from .phase73_engine import find_engine
from combat_pcg.contracts import require
from .common import read, write
from .multiscale_audit import sha
from learning_pcg.pcgrl.v2 import path_stability as replay

KEY = '059f7f1f38d1b622fa6045ef96fe9aff18ad5c3260d027573c348565b22a93f5'
DIAG = OUT / 'diagnosis'
SCRIPT = 'full_pcg/godot/phase73_contact.gd'


def probe():
    engine = find_engine(GODOT)
    other = '47072ac75e0e56333f6144d8614f90e95865b02ad882bedd0245328ecd7ace88'
    third = '50a9aa9abf1b5d88f58ede3e8943dec9df0ccd4bd4ba5ab771b34a4ba58ce1c2'
    for key, number, ticks in [(KEY, '02', [2721, 2723]), (KEY, '10', [3156]),
                               (other, '12', [2220]), (third, '04', [1530, 1534])]:
        folder = OUT / 'layouts' / key
        receipt = DIAG / f'contact_v2_{number}.json'
        if receipt.exists():
            continue
        attempt = folder / 'attempts' / number
        spec = read(attempt/'request.json')
        evidence = attempt/'result.json'
        original = read(evidence)
        require(sha(evidence) == read(attempt/'case_evidence.json')['sha256'], 'source changed')
        require(sha(engine) == read(attempt/'launch.json')['godot_sha256'], 'engine changed')
        spec.update(mode='fixed', replay=str(evidence), last_step=len(original['frames']),
                    watch=list(range(min(ticks)-2, max(ticks)+2)))
        result = replay.launch(engine, SCRIPT, spec, 'contact:'+original['case_id'],
                               [SCRIPT, replay.PROBE, replay.POLICY], output=DIAG, start_cap=6)
        data = read(result)
        equal = {k:data[k] == original[k] for k in ('frames','navigation','events')}
        print(number, equal, data['records'], flush=True)
        if all(equal.values()) and len(data['records']) == len(spec['watch']):
            write(receipt, dict(source=sha(evidence), probe=sha(result), matched=equal,
                                records=data['records'], attempt=result.parent.name))


if __name__ == '__main__':
    probe()
