"""Feedback-guided bounded scaling. Judge remains the only source of verdicts."""
from collections import defaultdict


def search(cases,check,*,limit=24,deadline=None):
    import time
    groups=defaultdict(list)
    for family,size,stdin in cases:groups[family].append((size,stdin))
    for rows in groups.values():rows.sort(key=lambda x:x[0])
    scores={name:0.0 for name in groups}; attempted=0; invalid=defaultdict(int); used=set()
    # Initial high boundary for each family; subsequent probes prioritize
    # measured CPU and explore untested families first.
    while groups and attempted<limit and (deadline is None or time.monotonic()<deadline):
        family=max(groups,key=lambda k:(k not in used,scores[k],len(groups[k])))
        rows=groups[family];size,stdin=rows.pop();used.add(family)
        result=check(family,size,stdin);attempted+=1
        timing=result.get('timing',{})
        scores[family]=max(scores[family],float(timing.get('max_cpu_s') or 0))
        counts=result.get('counts',{})
        if counts.get('invalid',0) and not counts.get('valid',0):invalid[family]+=1
        if not rows or invalid[family]>=3:del groups[family]
        if result.get('status') in ('auto_budget_or_done','budget_exceeded','deadline'):break
    return attempted
