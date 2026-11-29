"""Feedback-guided bounded scaling. Judge remains the only source of verdicts."""
from collections import defaultdict


def search(cases,check,*,limit=24,deadline=None):
    import time
    groups=defaultdict(list)
    for family,size,stdin in cases:groups[family].append((size,stdin))
    for rows in groups.values():rows.sort(key=lambda x:x[0])
    scores={name:0.0 for name in groups}; attempted=0; invalid=defaultdict(int); used=set(); visits=defaultdict(int); duplicates=defaultdict(int)
    # Initial high boundary for each family; subsequent probes prioritize
    # measured CPU and explore untested families first.
    while groups and attempted<limit and (deadline is None or time.monotonic()<deadline):
        family=max(groups,key=lambda k:(k not in used,scores[k]/(1+0.25*visits[k]),-visits[k],len(groups[k])))
        rows=groups[family];size,stdin=rows.pop();used.add(family)
        result=check(family,size,stdin);attempted+=1;visits[family]+=1
        timing=result.get('timing',{})
        cpu=max(float(timing.get('max_cpu_s') or 0),float(timing.get('group_max_cpu_s') or 0))
        mem=float(timing.get('max_memory_mb') or 0)
        scores[family]=max(scores[family],cpu/max(0.001,float(timing.get('time_limit_s') or 1)),mem/max(1,float(timing.get('memory_limit_mb') or 256)))
        counts=result.get('counts',{})
        if counts.get('invalid',0) and not counts.get('valid',0):invalid[family]+=1
        elif counts.get('valid',0):invalid[family]=0
        if counts.get('duplicate',0) and not counts.get('valid',0):duplicates[family]+=1
        else:duplicates[family]=0
        if not rows or invalid[family]>=3 or duplicates[family]>=4:del groups[family]
        if result.get('status') in ('auto_budget_or_done','budget_exceeded','deadline'):break
    return attempted
