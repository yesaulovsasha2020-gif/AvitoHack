"""Opt-in task-local background search. Only HTTP calls use worker threads.

All Session/RunStore mutations and Docker judge calls stay on the controller.
No second judge, framework or replacement model/tool protocol is introduced.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

from evaluation.dataset import digest
from evaluation.storage import RunStore,atomic_bytes,SCORING
from .generator import generate,profiles
from .session import dump,trace_append
from .exhaustive import families,next_cases,overlap_chat


class ParallelTask:
    def __init__(self,root,task,cfg,quota,notify,*,store=None):
        self.root=Path(root);self.task=task;self.cfg=cfg;self.quota=quota;self.notify=notify
        self.folder=self.root/'tasks'/task.id
        self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'parallel.json'
        self.state=json.loads(self.path.read_text()) if self.path.exists() else {
            'elapsed_s':0.0,'steps':0,'attempted':0,'finite_cursor':0,'profiles':{},'sources':[],
            'counts':{},'turn':0,'finalized':False}
        self.store=store if store is not None else RunStore(root)
        self.sessions={};self.items=None;self.api_error=False;self.deadline=0

    def save(self):
        atomic_bytes(self.path,(dump(self.state)+'\n').encode())

    def sync(self):
        # Slice boundaries only; never reread the growing journal per test.
        self.store=RunStore(self.root)
        for s in self.sessions.values():s.store=self.store

    def remaining(self):
        from .bench import solved_or_candidate
        return [s['id'] for s in self.task.solutions
                if not solved_or_candidate(self.store,self.task,s,self.cfg)]

    def search_deadline(self,start,end):
        # Leave room for validator/reference/two target runs and semantic
        # checker runs. Never fill the entire task budget before rechecking.
        limit=self.task.judge['time_limit_s']
        needed=(26+max(8,limit)+2*limit if hasattr(self.task,'supplied') else
                max(8,limit)+2*limit+2)
        return max(start,end-max(self.cfg['finalize_seconds'],needed+3))

    def session(self,sid,mode='manual',role=None):
        from .bench import session_for
        key=(sid,mode,role)
        if key not in self.sessions:
            cfg=dict(self.cfg)
            self.sessions[key]=session_for(self.root,self.task,sid,cfg,mode,self.deadline,
                                          store=self.store,role=role)
        s=self.sessions[key];s.store=self.store;s.hard_deadline=self.deadline;s.live_log=self.notify
        if hasattr(s,'shared_path') and s.shared_path.exists():
            shared=json.loads(s.shared_path.read_text())
            if shared.get('judge_revision')!=s.state.get('judge_revision'):
                s.read_revision(shared['judge_revision']);s.state.update(shared);s.save()
        return s

    def register(self,source,templates=True,schedule=None):
        h=digest(source);changed=False
        if h not in self.state['sources']:
            if len(self.state['sources'])>=3:return
            atomic_bytes(self.folder/'generators'/(h+'.py'),source.encode())
            self.state['sources'].append(h);changed=True
        for spec in profiles(schedule) or [{}]:
            key=digest(dump([h,spec,templates]))
            if key not in self.state['profiles']:
                if sum(p['source']==h for p in self.state['profiles'].values())>=8:break
                changed=True
                self.state['profiles'][key]={'source':h,'params':spec,'templates':templates,
                     'seed':0,'smoke':0,'steps':0,'counts':{},'stopped':None}
        if changed:self.save()

    def observe(self,session=None):
        path=self.folder/'generator.py'
        if path.exists():
            meta_path=self.folder/'generator-meta.json'
            meta=json.loads(meta_path.read_text()) if meta_path.exists() else {}
            source=path.read_text()
            if meta.get('sha256',digest(source))==digest(source):
                self.register(source,schedule=meta.get('profiles'))
        if session:
            saved=session._saved_generator()
            if saved:
                meta,source=saved
                self.register(source,meta['templates'],meta.get('profiles') or
                              [{k:meta[k] for k in ('mode','size') if meta.get(k) is not None}])

    def summary(self):
        return {'attempted':self.state['attempted'],'counts':self.state['counts'],
                'last_issue':self.state.get('last_issue'),
                'generators':len(self.state['sources']),
                'profiles':[{'id':k[:12],'requested':p['params'],'steps':p['steps'],
                             'counts':p['counts'],'stopped':p['stopped']}
                            for k,p in self.state['profiles'].items()]}

    def note_issue(self,label,kind,info):
        issue={'profile':label,'kind':kind}
        for key in ('reason','error_type','line','input_id'):
            if info.get(key) is not None:issue[key]=str(info[key])[:240]
        text=info.get('stdin',info.get('input_preview'))
        if isinstance(text,str):issue['input_preview']=text[:180]
        self.state['last_issue']=issue

    def step(self):
        from .bench import task_samples
        if (self.state['attempted']>=self.cfg['background_tests'] or
            time.monotonic()>=self.deadline or not self.remaining()):return False
        runner=next((self.session(sid) for sid in self.remaining() if self.session(sid).available()),None)
        if runner is None:return False
        if hasattr(runner,'generated') and not (self.task.supplied.get('validator') or runner.generated.get('validator')):
            return False
        self.observe()
        active=[(k,p) for k,p in self.state['profiles'].items() if not p['stopped']]
        self.state['turn']+=1
        family=None
        pending=self.state.get('pending')
        if pending:
            label=pending['label']
            family=self.state['profiles'].get(pending.get('profile'))
            cases=[self.store.read_input(self.task.id,h) for h in pending['inputs']]
        elif active and (self.state['turn']%3 or self.state.get('finite_complete')):
            # Visit every new family early, including a declared large profile.
            key,p=min(active,key=lambda kv:(kv[1]['steps'],kv[0]))
            source=(self.folder/'generators'/(p['source']+'.py')).read_text()
            if digest(source)!=p['source']:
                p['stopped']='source_corrupted'
                self.note_issue(key[:12],p['stopped'],{'reason':'Saved generator source checksum mismatch'})
                self.save();return True
            count=1 if p['smoke']<2 or p['params'].get('mode')=='stress' else self.cfg['background_batch']
            count=min(count,self.cfg['background_tests']-self.state['attempted'],runner.budget()['tests_left'])
            cases,info=generate(source,p['seed'],count,templates=p['templates'],**p['params'])
            p['seed']+=1;p['steps']+=1;family=p
            if cases is None:
                p['stopped']='generator_error';p['error']={k:info[k] for k in ('reason','line','error_type') if k in info}
                self.note_issue(key[:12],p['stopped'],info)
                self.save();return True
            label=key[:12]
            pending={'label':label,'profile':key}
        else:
            if self.items is None:self.items=families(task_samples(self.task))
            found,end,complete=next_cases(self.items,self.state['finite_cursor'],1)
            if not found:
                self.state['finite_cursor']=end;self.state['finite_complete']=complete
                self.save()
                return bool(active)
            cases=[text for _,text in found];label='finite'
            pending={'label':label,'cursor_after':end,'complete':complete}
        # Persist the exact unprocessed suffix before judging. An interrupted
        # batch resumes its inputs, not the next seed or a skipped cursor.
        pending['inputs']=[self.store.save_input(self.task.id,s) for s in dict.fromkeys(cases)]
        self.state['pending']=pending
        cases=[self.store.read_input(self.task.id,h) for h in pending['inputs']]
        self.save()
        if time.monotonic()>=self.deadline:
            self.save();return False
        runner.benchmark_stage='background:'+label
        result=runner.call('try_tests',{'inputs':[{'stdin':s} for s in cases],'stop_on_hit':False},origin='auto')
        counts=result.get('counts',{})
        checked=min(len(cases),result.get('checked',0))
        self.state['attempted']+=checked;self.state['steps']+=1
        total=Counter(self.state['counts']);total.update(counts);self.state['counts']=dict(total)
        if family:
            c=Counter(family['counts']);c.update(counts);family['counts']=dict(c)
            if result['status']=='budget_exceeded':
                pass  # Keep the unchecked suffix; a spent budget is not a bad generator.
            elif (result['status'] in ('tool_error','invalid_tool_call') or
                counts.get('invalid') or counts.get('unknown') or result.get('invalid_example')):
                family['stopped']='invalid_or_error'
                self.note_issue(label,family['stopped'],result.get('invalid_example') or result)
            elif checked and family['smoke']<2:
                family['smoke']+=1
            elif checked and not counts.get('valid'):
                family['stopped']='duplicate_only'
        pending['inputs']=pending['inputs'][checked:]
        if not pending['inputs'] or (family and family['stopped']):
            if label=='finite':
                self.state['finite_cursor']=pending['cursor_after']
                self.state['finite_complete']=pending['complete']
            self.state.pop('pending',None)
        trace_append(self.folder/'background.jsonl',{'family':label,'origin':'auto',
            'inputs':[digest(s) for s in cases],'status':result['status'],'counts':counts})
        self.save()
        return result.get('checked',0)>0

    def safe_step(self):
        try:return self.step()
        except Exception as exc:
            trace_append(self.folder/'background.jsonl',{'error':type(exc).__name__})
            return False

    def tail(self):
        while time.monotonic()<self.deadline and self.safe_step():pass

    def quick(self,request,primary):
        from .bench import ScopedQuota,quota_for,scope_for,task_context,read_state
        from .loop import run_loop
        if self.cfg['parallel_llms']<2 or self.api_error or self.deadline-time.monotonic()<30:return
        for sid in sorted(self.remaining(),key=lambda sid:sid==primary.id):
            s=self.session(sid,'qwen','quick')
            if s.state['finished'] or s.state['rounds']>=2 or not s.available():continue
            s.benchmark_context=task_context(self.root,self.task,self.cfg,read_state(self.root,self.task.id),sid,self.store)
            s.benchmark_context['parallel']=dict(self.summary(),primary_solution_id=primary.id)
            s.min_request_seconds=15
            base=quota_for(self.root,self.task.id,self.cfg,self.quota,sid+':quick')
            limits=dict(base.scopes)
            limits[scope_for(self.root,self.task.id)+':quick']={
                'total':max(1,self.cfg['task_total']//3),'output':max(1,self.cfg['task_output']//3)}
            q=ScopedQuota(self.quota,limits)
            def chat(msgs,**kw):
                kw['_deadline']=min(self.deadline,time.monotonic()+30)
                return overlap_chat(request,msgs,work=self.safe_step,**kw)
            result=run_loop(s,quota=q,chat=chat,max_rounds=s.state['rounds']+1,
                max_tokens=self.cfg['max_tokens'],deadline=self.deadline,
                allow_rag=self.cfg['rag'],allow_coverage=self.cfg['coverage'],
                allow_diagnostics=self.cfg['diagnostics'],stop_on_candidate=self.cfg['stop_on_candidate'])
            self.api_error=result['status']=='api_error';self.observe(s)
            if result['status']=='quota_exceeded':continue
            return

    def wrap(self,request,session):
        session.stop_paid=lambda:self.api_error
        def chat(msgs,**kw):
            # Model responses are immutable snapshots. Only HTTP runs off-thread.
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(request,msgs,**kw)
                try:
                    if not future.done():self.quick(request,session)
                except Exception as exc:
                    trace_append(self.folder/'background.jsonl',{'quick_error':type(exc).__name__})
                while not future.done() and self.safe_step():pass
                response=future.result()
            self.observe(session)
            from .bench import task_context,read_state
            session.benchmark_context.update(task_context(self.root,self.task,self.cfg,
                read_state(self.root,self.task.id),session.id,self.store))
            session.benchmark_context['parallel']=self.summary()
            return response
        return chat

    def finalize(self,deadline):
        if self.state.get('finalized'):return
        if hasattr(self.task,'supplied'):
            # External exporter preserves its stronger trust/revision checks.
            from .contest import export
            result=export({self.task.id:self.task},self.store,self.folder/'verified.zip',False,deadline=deadline)
        else:
            from evaluation.benchmark import export
            result=export([self.task],self.store,self.folder/'verified.zip',deadline=deadline)
        atomic_bytes(self.folder/'verified.report.json',(dump(result)+'\n').encode())
        self.state['finalized']=True;self.save()


def export_collected(root,tasks,store,output):
    """Pack already rechecked task bundles; never start work after task deadlines."""
    import io,zipfile
    entries={};details={};missing=[];failed=[]
    for pid,task in tasks.items():
        folder=Path(root)/'tasks'/pid
        path=folder/'verified.report.json'
        if not path.exists():missing.append(pid);continue
        with zipfile.ZipFile(folder/'verified.zip') as z:
            for name in z.namelist():
                sid=name[:-3]
                sol=next((s for s in task.solutions if s['id']==sid),None)
                if sol is None or name!=sid+'.in':continue
                content=z.read(name)
                key=digest(content)
                row=store.cache.get((sid,task.fingerprint(sol),key),{})
                if (row.get('status')!='verified' or row.get('verdict') not in SCORING or
                    row.get('strategy')!='export_recheck'):continue
                try:
                    saved=store.read_input(pid,key).encode()
                except (OSError,ValueError) as exc:
                    store.reject_unreadable_export(task,sol,row,type(exc).__name__)
                    failed.append(sid)
                    continue
                if content!=saved:continue
                entries[name]=content;details[sid]={'selected':{'input_hash':key,'verdict':row['verdict']}}
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w',zipfile.ZIP_DEFLATED) as z:
        for name,content in sorted(entries.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,content)
    atomic_bytes(output,data.getvalue())
    return {'zip':str(output),'count':len(entries),'entries':sorted(entries),'details':details,
            'failed_rechecks':failed,'unfinalized_tasks':missing,'mode':'collected_current_export_rechecks'}
