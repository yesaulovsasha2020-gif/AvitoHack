"""Audit-only structural mutation comparison on independently made toy schemas."""
from dataclasses import dataclass
from itertools import islice, product
import json
import re

from agent.exhaustive import families, next_cases


@dataclass(frozen=True)
class Toy:
    label: str
    samples: list
    validity: object
    proposals: object
    measure: object


def valid_indexed(text):
    """Independent check for names then a list of 1-based lookups."""
    try:
        head,*body=text.splitlines()
        n=int(head)
        names=body[:n]
        k=int(body[n])
        lookups=list(map(int,body[n+1].split()))
        return (1<=n<=64 and len(body)==n+2 and len(set(names))==n
                and all(re.fullmatch('[a-z]{1,48}',s) for s in names)
                and 1<=k<=8 and len(lookups)==k and all(1<=v<=n for v in lookups))
    except (IndexError,ValueError):
        return False


def indexed_proposals():
    for n, prefix, k in product((2,4,16,64),(0,5,35),(1,2,4,8)):
        names=['a'*prefix+chr(97+i//26)+chr(97+i%26) for i in range(n)]
        idx=[str(1+((2*i+1)%n)) for i in range(k)]
        yield '\n'.join([str(n),*names,str(k),' '.join(idx)])+'\n'


def valid_graph(text):
    """Independent simple connected graph checker, trailing endpoints."""
    try:
        head,*body=text.splitlines()
        n,m=map(int,head.split())
        if not 2<=n<=64 or not n-1<=m<=512 or len(body)!=m+1:
            return False
        edges=[tuple(map(int,line.split())) for line in body[:-1]]
        s,t=map(int,body[-1].split())
        if s==t or min(s,t)<1 or max(s,t)>n:
            return False
        adj=[set() for _ in range(n)]
        for u,v in edges:
            if not 1<=u<=n or not 1<=v<=n or u==v or v-1 in adj[u-1]:
                return False
            adj[u-1].add(v-1);adj[v-1].add(u-1)
        todo=[0];seen={0}
        while todo:
            new=adj[todo.pop()]-seen
            seen.update(new);todo.extend(new)
        return len(seen)==n
    except (IndexError,ValueError):
        return False


def graph_proposals():
    for n, stride, term in product((3,4,16,32,64),(1,2,3,4),(1,2,3)):
        edges={(i,i+1) for i in range(1,n)}
        edges.update((i,i+stride) for i in range(1,n-stride+1))
        end=min(n,term+1)
        yield '\n'.join([f'{n} {len(edges)}',*(f'{u} {v}' for u,v in sorted(edges)),f'1 {end}'])+'\n'


def summarize(values,toy):
    unique=set(values)-set(toy.samples)
    good=[v for v in unique if toy.validity(v)]
    values=[toy.measure(v) for v in good]
    return {'raw':len(unique),'valid_unique':len(good),
            'max_size':max(values,default=0),'size_levels':sorted(set(values))}


def main():
    fixtures=[
        Toy('counted_names_and_indices',['3\nrain\nsun\nsnow\n2\n2 3\n'],
            valid_indexed,indexed_proposals,lambda text:int(text.splitlines()[0])),
        Toy('connected_simple_graph_with_tail',['3 2\n1 2\n2 3\n1 3\n'],
            valid_graph,graph_proposals,lambda text:int(text.split()[0])),
    ]
    result={}
    for toy in fixtures:
        values,_,_=next_cases(families(toy.samples),0,48)
        result[toy.label]={'sample_shaped':summarize([v for _,v in values],toy),
                           'declared_shape':summarize(list(islice(toy.proposals(),48)),toy)}
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
