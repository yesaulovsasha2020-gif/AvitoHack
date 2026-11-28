"""Compare retrieval on the same DB. Read-only; no Qwen and no judge execution."""
import json
from pathlib import Path
import time
from unittest.mock import patch

from agent.rag_guidance import choose
from agent.rag_replay import historical, select
from evaluation.dataset import examples, load_task
from retrieval import rag


def measure(searcher):
    result={}
    for pid in range(1,11):
        task = load_task(pid)
        samples=examples(task)
        start=time.monotonic()
        records,ranked=historical(searcher,task.statement)
        elapsed=time.monotonic()-start
        picked,stats=select(records,samples,task.judge['validator'],'adapted',24)
        hints=choose(records,ranked,samples)
        result[str(pid)]={
            'wall_s':round(elapsed,4),'selected':stats['selected'],
            'by_kind':stats['selected_by_kind'],
            'not_in_official_samples':sum(r['candidate'] not in samples for r in picked),
            'ranked_ids':[r['id'] for r in ranked],
            'hints':len(hints),
            'hints_directly_valid':sum(task.judge['validator'](x['input']) for x in hints)}
    return result


def main():
    from tokenizers import Tokenizer
    tokenizer=Tokenizer.from_file(str(rag.ROOT/'model/tokenizer.json'))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    lengths={}
    for pid in range(1,11):
        query,hints,_,_=rag.query_features(load_task(pid).statement)
        lengths[str(pid)]={'query_tokens_without_cut':len(tokenizer.encode('query: '+query).ids),
                           'hints_tokens_without_cut':len(tokenizer.encode('query: '+hints).ids)}
    result={'query_lengths':lengths}
    for kind in ('embedding','lexical'):
        start=time.monotonic()
        if kind=='embedding':
            searcher=rag.CountertestSearch()
        else:
            with patch.object(rag,'VEC',Path('/__audit_deliberately_missing_vectors__')):
                searcher=rag.CountertestSearch()
        assert searcher.mode==kind,searcher.mode
        cold=round(time.monotonic()-start,4)
        try:
            result[kind]={'init_s':cold,'tasks':measure(searcher)}
        finally:
            searcher.db.close()
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
