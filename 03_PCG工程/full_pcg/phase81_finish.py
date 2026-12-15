"""Final continuation including the audited compound rejection on 7212028 C-5-04."""
from .phase81_final import OUT,engine,certify,resume,decide
from .phase81_risk import evaluate
from .common import digest
from combat_pcg.contracts import require


def verdict(base,key,result):
    if key!='9376db9b6cf299ba63dd2f7bd4e0e64da361c45116e69cb6a4dbe81cf521d825':
        return decide(base,key,result)
    review=evaluate(base/'layouts'/key)
    require(review['certificate']=='6ce9193680d071331b9578e7669e500748dc88899820c853d3d47b17f1505ba0'
            and result['status']=='ERROR' and not result['scores']
            and review['raster']==dict(player=[0,2,[[112,115]],[]])
            and review['observations']['warnings']==12 and len(review['overlong'])==1
            and review['overlong'][0]['step']==1252,'not the audited compound error')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=review|dict(layout=key,
                schema='phase81-raster-and-contact-rejection/1',gate=digest(result['mechanism_gate'])))


engine.adjudicate=verdict


if __name__=='__main__':
    certify()
    engine.lockfile(OUT/'review09.json',dict(previous=engine.sha(OUT/'review08.json'),
                  error=engine.sha(OUT/'run13.err'),code=engine.sha(engine.ROOT/'full_pcg/phase81_finish.py')))
    resume()
