"""Read-only/mock audit. Run from repository root with PYTHONPATH=tests:."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
from zipfile import ZipFile

from agent.bench import config_for, execute
from agent.exhaustive import families, next_cases
from agent.offline import sample_candidates
from agent.quota import Quota
from agent.rag_replay import plausible_layout, retrieved_for, select
from agent.search_state import remember_strategy
from evaluation.dataset import examples, load_task
from test_stage_one import analyses, reply, task



def triage_under_budget():
    """One round of coverage per target; compare opportunity, not quality."""
    t = task(3)
    results = {}
    for use_triage in (True, False):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / 'run'
            quota = Quota(root / 'q.json')
            cfg = config_for({t.id: t}, [t.id], None, False, rag=False, diagnostics=False,
                coverage=False, first_rounds=1, max_rounds=1, random_tests=0,
                bootstrap_tests=0, shared_triage=use_triage)
            requests = []
            def provider(messages, **kwargs):
                data = json.loads(messages[1]['content'])
                phase = data.get('phase', 'targeted')
                requests.append(phase)
                if phase == 'shared_triage':
                    return reply({'analyses': analyses([s['id'] for s in t.solutions]), 'inputs': []})
                return reply({'finish': True})
            def identity(code, language, stdin, **kwargs):
                return {'status': 'OK', 'stdout': stdin, 'cpu_s': .001, 'stderr': ''}
            with patch('sandbox.checker.run', side_effect=identity):
                report = execute(run, {t.id: t}, cfg, quota, chat=provider, notify=lambda _: None)
            results[str(use_triage)] = {'requests': requests, 'score': report['score'],
                'stop': report['stop_reason']}
    return results


def invalid_then_strategy():
    state = {'last_hypothesis': 'preprocessing common prefixes',
             'last_test_plan': {'trigger': 'large legal size', 'test_family': 'long common prefix'}}
    outcomes = [{'status': 'invalid', 'counts': {'invalid': 1}, 'tested': False}]
    directives = []
    for round_id in (1, 2):
        state['rounds'] = round_id
        directives.append(remember_strategy(state, outcomes))
    return {'history': state['strategy_history'], 'directives': directives}


def provisional_cache():
    """See whether a later superseding same-revision result removes a candidate."""
    from agent.external import candidate_rows
    from evaluation.storage import RunStore
    t = task(1)
    sol = t.solutions[0]
    with TemporaryDirectory() as tmp:
        s = RunStore(tmp)
        evidence = {'judge_revision': 'a' * 64, 'validity': 'provisional_validator',
                    'reproduced': True}
        s.append(t, sol, '2\n', {'status':'candidate','verdict':'WA','evidence':evidence},strategy='fixture')
        before = len(candidate_rows(s,t,sol))
        s.append(t, sol, '2\n', {'status':'passed','reason':'synthetic later recheck','evidence':evidence},
                 strategy='export_recheck')
        return {'before':before,'after':len(candidate_rows(s,t,sol)),
                'latest_status':s.lookup(t,sol,'2\n')['status']}


def backend_and_plan():
    """No keys read, no model requests. Command config and mock dispatch only."""
    from agent import model
    from types import SimpleNamespace
    t = task(1)
    def cfg():
        return config_for({t.id:t}, [t.id], None, False, rag=False)
    with patch.dict('os.environ', {'AVITOHACK_API_PROVIDER':'contest'}):
        c = cfg()
    with patch.dict('os.environ', {'AVITOHACK_API_PROVIDER':'groq'}):
        g = cfg()
        sent = {}
        def create(**kw):
            sent.update(kw)
            return None
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        model.chat([],client=client,max_tokens=1600,response_format={'type':'json_object'})
    return {'contest_backend_plan':c.get('api_backend'),
            'groq_backend_plan':g.get('api_backend'),
            'default_output_cap_in_plan':c.get('output_budget'),
            'wall_seconds_in_plan':c.get('wall_seconds'),
            'groq_request_fields_without_network':sent}


def measure_pools():
    """Measure warm retrieval, shape pressure and sample mutations, no judge executions."""
    out = {}
    for pid in (1,2,3,4,5,6,7,8,9,10):
        t = load_task(pid)
        samples = examples(t)
        validator = t.judge['validator']
        fs = families(samples)
        hits, _, _ = next_cases(fs,0,48)
        candidates = [x for _,x in hits]
        b = sample_candidates(t,'mixed',24)
        start = time.monotonic()
        records, ranked = retrieved_for(t.statement)
        elapsed = time.monotonic()-start
        selected, stats = select(records,samples,validator,'adapted',24)
        ext, ext_stats = select(records,samples,lambda s: plausible_layout(s,samples),'adapted',24)
        out[str(pid)] = {'finite_first_48_raw':len(candidates),
            'finite_unique':len(set(candidates)),
            'finite_valid_unique':sum(validator(x) for x in set(candidates)),
            'finite_max_bytes':max((len(x.encode()) for x in candidates),default=0),
            'sample_max_bytes':max((len(x.encode()) for x in samples),default=0),
            'bootstrap_valid':len(b),'bootstrap_max_bytes':max((len(x.encode()) for x in b),default=0),
            'retrieval_seconds':round(elapsed,3),'rag_top_titles':[x['title'] for x in ranked[:3]],
            'rag_local':stats,'rag_external_layout_selected':len(ext),
            'would_pass_trusted_validator':sum(validator(x['candidate']) for x in ext),
            'rag_selected_max_bytes':max((len(x['candidate'].encode()) for x in selected),default=0)}
    return out


def archive_evidence():
    """One pass over selected JSONL members, no extraction of corpora or credentials."""
    roots = ('release-integrated','qwen-tool-review-2026-11-28','workflow-verified-2026-11-28')
    out = {}
    for label in roots:
        results = Counter()
        examples_by_sid = {}
        responses = set()
        response_counts = Counter()
        model_counts = Counter()
        with ZipFile(Path('reports') / label / 'raw-logs.zip') as z:
            for member in z.namelist():
                if not member.endswith(('/rounds.jsonl','/trace.jsonl')):
                    continue
                match = re.search(r'/([0-9]+-[0-9]+)/',member)
                if match is None:
                    continue
                sid = match.group(1)
                for raw in z.read(member).splitlines():
                    if not raw.strip():
                        continue
                    row = json.loads(raw)
                    if member.endswith('/rounds.jsonl') and isinstance(row.get('response'),(str,dict)):
                        key = row.get('reservation_id') or (sid,row.get('at'),str(row['response']))
                        if key in responses:
                            continue
                        responses.add(key)
                        response_counts[row.get('finish_reason') or 'missing'] += 1
                        if sid.split('-')[0] in ('3','6','8','9'):
                            try:
                                action = row['response'] if isinstance(row['response'],dict) else json.loads(row['response'])
                            except ValueError:
                                continue
                            if isinstance(action,dict) and 'hypothesis' in action:
                                slot = examples_by_sid.setdefault(sid,[])
                                if len(slot)<12:
                                    slot.append({'round':row.get('round'),'hypothesis':str(action['hypothesis'])[:260]})
                    if member.endswith('/trace.jsonl') and row.get('origin')=='model':
                        tool = row.get('tool')
                        result = row.get('result') or {}
                        results[str(tool)+':'+str(result.get('status'))] += 1
                        for k,v in (result.get('counts') or {}).items():
                            if isinstance(v,int):
                                model_counts[str(k)] += v
        out[label]={'response_finish':dict(response_counts),'model_trace_statuses':dict(results),
            'batch_counts_nonexclusive':dict(model_counts),'hard_target_hypotheses':examples_by_sid}
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=('mock','pools','archives'))
    args = ap.parse_args()
    if args.mode=='mock':
        value={'triage':triage_under_budget(),'generator_repair_history':invalid_then_strategy(),
               'candidate_latest':provisional_cache(),'plan_backend':backend_and_plan()}
    elif args.mode=='pools':
        value=measure_pools()
    else:
        value=archive_evidence()
    print(json.dumps(value,indent=2,ensure_ascii=False))
