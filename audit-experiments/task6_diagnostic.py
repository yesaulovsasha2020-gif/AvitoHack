"""Development-only public task 6 diagnosis. Never load these inputs into a clean run."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from evaluation.dataset import load_task, examples
from evaluation.benchmark import check_group
from evaluation.storage import RunStore


def proposals():
    for a in (3,5,7,9):
        # Favoring one offer by its ratio does not eliminate exact
        # combinations or rounding boundaries. Vary both dimensions.
        for relation in (-1,0,1):
            b=2*a+relation
            offers=[a,b,1]+[1]*28
            for want in (b-1,b,b+1,a+b-1,a+b,a+b+1):
                yield want,offers,'relative_ratio'
    for a,b,c in ((2,3,7),(3,5,11),(4,9,19),(5,11,23)):
        for want in (b-1,b,b+1,c-1,c,c+1):
            yield want,[a,b,c]+[1]*28,'three_offers'


def exact_cost(want,offers):
    # Small independent dynamic program over achieved coverage, saturated at M.
    best=[10**9]*(want+1)
    best[0]=0
    for covered in range(want):
        for i,additional in enumerate(offers):
            k=min(want,covered+additional)
            best[k]=min(best[k],best[covered]+(1<<i))
    return best[-1]


def main():
    task=load_task(6)
    evidence={}
    reference_mismatches=0
    costs=Counter()
    start=time.monotonic()
    with TemporaryDirectory() as tmp:
        store=RunStore(tmp)
        samples=set(examples(task))
        for stdin in samples:
            check_group(task,stdin,store,strategy='samples',unsolved_only=True)
        baseline=[s['id'] for s in task.solutions if store.verified(task,s)]
        seen=set(samples)
        for want,offers,family in proposals():
            stdin=str(want)+'\n'+' '.join(map(str,offers))+'\n'
            if stdin in seen:
                continue
            seen.add(stdin)
            assert task.judge['validator'](stdin)
            truth=exact_cost(want,offers)
            result=check_group(task,stdin,store,strategy=family,unsolved_only=True)
            costs[family]+=1
            for sid,row in result.items():
                if row.get('expected') is not None:
                    reference_mismatches+=int(row['expected'].strip()!=str(truth))
                if row['status']=='verified' and sid not in evidence:
                    evidence[sid]={'family':family,'verdict':row['verdict'],
                                   'checked_through':sum(costs.values())}
            if all(store.verified(task,s) for s in task.solutions):
                break
    data={'samples_verified':baseline,'new_verified':evidence,'proposals_by_family':dict(costs),
          'independent_reference_mismatches_in_observed_rows':reference_mismatches,
          'seconds':round(time.monotonic()-start,3)}
    print(json.dumps(data,indent=2))


if __name__=='__main__':
    main()
