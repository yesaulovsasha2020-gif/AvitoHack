"""Cheap, deterministic feedback policy for task-local background search.

No model calls, no judge changes, and no inferred validity. Profiles are
evaluated on actual validated inputs; unsuccessful hypotheses are advisory.
"""
from collections import Counter

MAX_ACTIVE_SOURCES=3
MAX_QUEUED_SOURCES=2
MAX_REFRESHES=2
FINITE_LIMIT=48
VALID_STAGNATION=32
SOURCE_VALID_STAGNATION=48
PROFILE_SECONDS=24
SOURCE_SECONDS=35


def stats(profile):
    c=profile.get("counts",{})
    return {k:int(c.get(k,0)) for k in ("valid","invalid","unknown","duplicate","verified")}


def record(profile,counts,checked,elapsed,hits=(),error=None):
    """Update a bounded recent window without losing cumulative counts."""
    profile["checked"]=profile.get("checked",0)+checked
    profile["elapsed_s"]=round(profile.get("elapsed_s",0.0)+elapsed,3)
    profile["hits"]=sorted(set(profile.get("hits",[]))|set(hits))
    if hits:
        profile["valid_since_hit"]=0
        profile["seconds_since_hit"]=0.0
    else:
        profile["valid_since_hit"]=profile.get("valid_since_hit",0)+counts.get("valid",0)
        profile["seconds_since_hit"]=round(profile.get("seconds_since_hit",0.0)+elapsed,3)
    window=profile.setdefault("window",[])
    window.append({"checked":checked,**{k:counts.get(k,0) for k in ("valid","invalid","unknown","duplicate")},
                   "hits":len(hits)})
    profile["window"]=window[-4:]
    if error:
        profile["last_error"]=error


def stop_reason(profile):
    """Don't discard a mixed batch after one invalid candidate."""
    w=profile.get("window",[])
    if not w:return None
    last=w[-1]
    if last["checked"] and not last["valid"] and last["invalid"]==last["checked"]:
        return "invalid_or_error"
    recent=Counter()
    for x in w[-3:]:recent.update(x)
    if len(w)>=2 and all(x["checked"] and not x["valid"] for x in w[-2:]):
        return "duplicate_only" if recent["duplicate"] and not recent["invalid"] and not recent["unknown"] else "no_valid_progress"
    if len(w)>=3 and recent["checked"]>=6 and 4*recent["valid"]<recent["checked"]:
        return "low_valid_yield"
    if profile.get("valid_since_hit",0)>=VALID_STAGNATION and len(w)>=3:
        return "stagnant_valid_search"
    if profile.get("seconds_since_hit",0)>=PROFILE_SECONDS and profile.get("valid_since_hit",0)>=4:
        return "stagnant_slow_search"
    return None


def finite_stop(profile):
    if profile.get("checked",0)>=12:return "finite_family_cap"
    w=profile.get("window",[])
    if len(w)>=4 and all(x["checked"] and not x["valid"] for x in w[-4:]):
        return "finite_no_valid_progress"
    return None


def source_stopped(progress,profiles):
    if not profiles or any(not p.get("steps") and not p.get("stopped") for p in profiles):
        return False
    return (progress.get("valid_since_hit",0)>=SOURCE_VALID_STAGNATION or
            (progress.get("seconds_since_hit",0)>=SOURCE_SECONDS and progress.get("valid_since_hit",0)>=4))


def source_victim(state):
    """Only retire spent sources. Untested/productive ones keep their slots."""
    pending=state.get("pending",{}).get("profile")
    candidates=[]
    for h in state["sources"]:
        rows=[(k,p) for k,p in state["profiles"].items() if p["source"]==h]
        if not rows or any(k==pending for k,_ in rows):continue
        if all(p.get("stopped") for _,p in rows):
            candidates.append((sum(len(p.get("hits",[])) for _,p in rows),
                               -sum(p.get("steps",0) for _,p in rows),h))
    return min(candidates)[-1] if candidates else None


def priority(item):
    key,p=item
    # Explore each new family once, then rotate. Give productive profiles
    # a modest advantage without starving a new or less-visited family.
    return (p.get("steps",0)>0,
            p.get("steps",0)-min(2,len(p.get("hits",[]))),key)


def refresh_reason(state):
    if state.get("attempted",0)==0 and not state.get("profiles"):
        return "no_generator"
    active=[p for p in state["profiles"].values() if not p.get("stopped")]
    if not active:
        return "all_generators_exhausted" if state.get("profiles") or state.get("retired") else "no_generator"
    return None


def compact_profile(key,p):
    return {"id":key[:12],"requested":p["params"],"steps":p["steps"],
            "counts":stats(p),"hits":p.get("hits",[]),"stopped":p.get("stopped"),
            "family":p.get("family","")[:100],
            "raw_duplicates":p.get("raw_duplicates",0),
            **({"error":p.get("last_error") or p.get("error")} if p.get("last_error") or p.get("error") else {})}

def task_priority(last_slice,original_index):
    """Later global passes prefer actionable evidence and observed progress.
    Every unfinished task still receives its fair slice, subject to hard caps.
    """
    closed=last_slice.get("closed",0)
    return (-int(bool(last_slice.get("pending_evidence"))),
            -int(bool(closed)), -closed/max(1,last_slice.get("seconds",1)),
            original_index)


def deep_stop_reason(profile):
    """No-hit streaks are not exhaustion; only bad yield can retire a profile."""
    w=profile.get("window",[])
    if not w:return None
    if len(w)>=2 and all(x["checked"] and x["invalid"]==x["checked"] for x in w[-2:]):
        return "invalid_or_error"
    if len(w)>=4 and all(x["checked"] and not x["valid"] for x in w[-4:]):
        return "duplicate_only" if all(x["duplicate"]==x["checked"] for x in w[-4:]) else "no_valid_progress"
    return None

def contest_stop(profile):
    """Unknown validity is expected on closed tasks. Bound unproductive families."""
    recent=profile.get("window",[])
    if len(recent)>=2 and all(x["checked"] and x["invalid"]==x["checked"] for x in recent[-2:]):
        return "invalid_or_error"
    if len(recent)>=3 and all(x["checked"] and x["duplicate"]>=x["checked"] for x in recent[-3:]):
        return "duplicate_only"
    limit=256 if profile.get("hits") or profile.get("novel_observations") else 96
    if profile.get("checked",0)>=limit:
        return "profile_budget"
    return None


DEEP_WEIGHTS={"random":35,"exhaustive":25,"structured":20,"boundary":15,"stress":5}

def deep_priority(item,active):
    key,p=item
    mode=p["params"].get("mode","random")
    peers=[q for _,q in active if q["params"].get("mode","random")==mode]
    work=sum(q.get("elapsed_s",0) for q in peers)
    # Explore every new profile once. Then balance observed time per family,
    # and rotate within each family, giving useful profiles a modest advantage.
    return (p.get("steps",0)>0,work/DEEP_WEIGHTS.get(mode,35),
            p.get("elapsed_s",0)/(1+min(2,len(p.get("hits",[])))*.25),p.get("steps",0),key)

def contest_priority(item,active):
    key,profile=item
    explored,mode_time,profile_time,steps,_=deep_priority(item,active)
    diversity=min(3,profile.get("novel_observations",0))
    return explored,mode_time,profile_time/(1+diversity*.2),steps,key
