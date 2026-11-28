"""Bounded report overhead experiment with synthetic records in a temp directory."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from agent.bench import config_for, make_report
from agent.quota import Quota
from evaluation.dataset import load_task
from evaluation.storage import RunStore


def measure():
    result=[]
    ts={str(i):load_task(i) for i in range(1,6)}
    for n in (0,1000,5000):
        with TemporaryDirectory() as work:
            root=Path(work)/'run'
            root.mkdir()
            cfg=config_for(ts,list(ts),None,False,rag=False,parallel_search=True)
            quota=Quota(Path(work)/'quota.json')
            st=RunStore(root)
            # Valid journal shape, no use by ordinary judge, no input files needed for passed rows.
            pids=list(ts)
            with st.journal.open('w') as stream:
                for i in range(n):
                    t=ts[pids[i%len(pids)]]
                    s=t.solutions[(i//len(pids))%len(t.solutions)]
                    row=dict(problem_id=t.id,solution_id=s['id'],fingerprint=t.fingerprint(s),
                             input_hash=hex(i+1)[2:].zfill(64),input_bytes=10,status='passed',
                             strategy='auto:background:finite:try_tests')
                    stream.write(json.dumps(row)+'\n')
            writes=Counter()
            from agent.quota import atomic_bytes
            def record(path, data):
                writes[Path(path).name]+=1
                return atomic_bytes(path,data)
            times=[]
            with patch('agent.quota.atomic_bytes',side_effect=record):
                for _ in range(3):
                    start=time.monotonic()
                    make_report(root,ts,cfg,quota,'slice_complete')
                    times.append(round(time.monotonic()-start,4))
            result.append({'rows':n,'repetitions':len(times),'wall_seconds':times,
                           'quota_writes_total':dict(writes),'checks_bytes':st.journal.stat().st_size})
    return result


if __name__=='__main__':
    print(json.dumps(measure(),indent=2))
