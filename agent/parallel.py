"""Task-local background search with optional independent stress lane.

The default mode keeps one controller; two-worker deep search shares a
thread-safe store and persistent sandbox while separating session state.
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
from . import adaptive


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
        self._lane=None;self._stress_owner=False
        self.adaptive=cfg.get('adaptive_search',True)
        self.deep=bool(self.adaptive and cfg.get('background_llm_percent',0))
        self.source_limit=6 if cfg.get("local_gpu") else 12 if self.deep else adaptive.MAX_ACTIVE_SOURCES
        self.queue_limit=8 if self.deep else adaptive.MAX_QUEUED_SOURCES
        self.finite_limit=512 if self.deep or cfg.get("local_gpu") else adaptive.FINITE_LIMIT
        if self.adaptive:
            for k,v in (('source_meta',{}),('retired',{}),('queued',[]),('finite_families',{}),
                        ('finite_attempted',0),('refresh_requests',0),('last_refresh_at',0),
                        ('generator_errors',0),('source_progress',{})):
                self.state.setdefault(k,v)

    def save(self):
        atomic_bytes(self.path,(dump(self.state)+'\n').encode())

    def sync(self):
        if self._lane is not None:return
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
        if self._stress_owner and mode=='manual':role='stress'
        key=(sid,mode,role)
        if key not in self.sessions:
            cfg=dict(self.cfg)
            self.sessions[key]=session_for(self.root,self.task,sid,cfg,mode,self.deadline,
                                          store=self.store,role=role)
        s=self.sessions[key];s.store=self.store;s.hard_deadline=self.deadline;s.live_log=self.notify
        if self.cfg.get("closed_contest"):
            s.cancel_check=self.cancel
        if hasattr(s,'shared_path') and s.shared_path.exists():
            shared=json.loads(s.shared_path.read_text())
            if shared.get('judge_revision')!=s.state.get('judge_revision'):
                s.read_revision(shared['judge_revision']);s.state.update(shared);s.save()
        return s

    def _record_event(self,kind,**data):
        trace_append(self.folder/'background.jsonl',{'family':'controller','event':kind,**data})

    def _retire(self,h):
        rows={k:p for k,p in self.state['profiles'].items() if p['source']==h}
        archive=self.state['retired'].setdefault(h,{'profiles':{}})
        archive['meta']=self.state['source_meta'].pop(h,{})
        archive['profiles'].update(rows)
        archive['progress']=self.state['source_progress'].pop(h,{})
        for k in rows:del self.state['profiles'][k]
        self.state['sources'].remove(h)
        self._record_event('generator_retired',source=h,
            reasons=sorted({p.get('stopped') or 'replaced' for p in rows.values()}))

    def register(self,source,templates=True,schedule=None,*,author=None,seed=0):
        if self._lane is not None:
            self._lane.submit(source,templates,schedule,author,seed)
            return True
        h=digest(source);changed=False
        specs=profiles(schedule) or [{}]
        if self.adaptive and h in self.state['retired']:
            # A different explicit size/mode is new work, but observing the
            # old setup/source must not revive already retired profiles.
            spent=self.state['retired'][h]['profiles']
            specs=[spec for spec in specs if digest(dump([h,spec,templates])) not in spent]
            if not specs:return False
        if h not in self.state['sources']:
            if len(self.state['sources'])>=self.source_limit:
                if not self.adaptive:return False
                victim=adaptive.source_victim(self.state)
                if victim is None:
                    if not any(x['source']==h for x in self.state['queued']):
                        atomic_bytes(self.folder/'generators'/(h+'.py'),source.encode())
                        queue=self.state['queued']
                        queue.append({'source':h,'templates':templates,'schedule':specs,
                                      'author':author or {},'seed':seed})
                        self.state['queued']=queue[-self.queue_limit:]
                        self._record_event('generator_queued',source=h,author=author or {})
                        self.save()
                    return False
                self._retire(victim)
            atomic_bytes(self.folder/'generators'/(h+'.py'),source.encode())
            self.state['sources'].append(h);changed=True
            if self.adaptive:
                self.state['source_meta'][h]=author or {}
                self.state['queued']=[x for x in self.state['queued'] if x['source']!=h]
                self._record_event('generator_registered',source=h,author=author or {},profiles=specs)
        for spec in specs:
            key=digest(dump([h,spec,templates]))
            if key not in self.state['profiles']:
                if sum(p['source']==h for p in self.state['profiles'].values())>=8:break
                changed=True
                meta=self.state.get('source_meta',{}).get(h,{})
                self.state['profiles'][key]={'source':h,'params':spec,'templates':templates,
                     'seed':seed%(2**31),'smoke':0,'steps':0,'counts':{},'stopped':None,
                     **({'family':meta.get('family','')} if self.adaptive else {})}
        if changed:self.save()
        return changed

    def _promote(self):
        if self._lane is not None:return
        if not self.adaptive or not self.state['queued']:return
        if len(self.state['sources'])>=self.source_limit and not adaptive.source_victim(self.state):
            return
        item=self.state['queued'][0];h=item['source']
        try:
            source=(self.folder/'generators'/(h+'.py')).read_text()
            if digest(source)!=h:raise ValueError('source corrupted')
        except (OSError,ValueError):
            self.state['queued'].pop(0);self.save();return
        self.register(source,item['templates'],item['schedule'],author=item['author'],seed=item['seed'])
        self.state['queued']=[x for x in self.state['queued'] if x['source']!=h]
        self.save()

    def observe(self,session=None):
        path=self.folder/'generator.py'
        if path.exists():
            meta_path=self.folder/'generator-meta.json'
            meta=json.loads(meta_path.read_text()) if meta_path.exists() else {}
            source=path.read_text()
            if meta.get('sha256',digest(source))==digest(source):
                self.register(source,schedule=meta.get('profiles'),author={'role':'setup','family':'initial'},
                              seed=2 if self.adaptive else 0)
        if session:
            # Consume proposals from this response, even if a partially valid
            # batch did not qualify as a generally reusable saved generator.
            proposals=getattr(session,'background_proposals',[])
            session.background_proposals=[]
            plan=session.state.get('last_test_plan',{})
            author={'role':getattr(session,'role',None) or 'main','solution':session.id,
                    'round':session.state.get('rounds',0),
                    'family':str(plan.get('test_family') or session.state.get('last_hypothesis',''))[:160]}
            if self.adaptive:
                for proposal in proposals:
                    proposed_author=dict(author)
                    if proposal.get('rag_source_id'):
                        proposed_author['rag_source_id']=proposal['rag_source_id']
                    self.register(proposal['source'],proposal['templates'],proposal['schedule'],
                                  author=proposed_author,seed=proposal['seed'])
            saved=session._saved_generator()
            if saved and not (self.adaptive and any(
                    digest(p['source'])==saved[0]['sha256'] for p in proposals)):
                meta,source=saved
                self.register(source,meta['templates'],meta.get('profiles') or
                              [{k:meta[k] for k in ('mode','size') if meta.get(k) is not None}],
                              author=dict(meta.get('author',author),**(
                                  {'rag_source_id':meta['rag_source_id']} if meta.get('rag_source_id') else {})),
                              seed=(meta['seed']+max(1,meta['checked_valid'])) if self.adaptive else 0)
        self._promote()

    def summary(self):
        if self._lane is not None:
            from copy import deepcopy
            return deepcopy(self._lane.snapshot)
        if not self.adaptive:
            return {'attempted':self.state['attempted'],'counts':self.state['counts'],
                'last_issue':self.state.get('last_issue'),
                    'generators':len(self.state['sources']),
                    'profiles':[{'id':k[:12],'requested':p['params'],'steps':p['steps'],
                                 'counts':p['counts'],'stopped':p['stopped']}
                                for k,p in self.state['profiles'].items()]}
        rows=list(self.state['profiles'].items())
        # Bound prompt feedback: representative active/failed families rather
        # than every source, every test and every retired profile.
        active=[(k,p) for k,p in rows if not p.get('stopped')]
        stopped=[(k,p) for k,p in rows if p.get('stopped')]
        retired=[(k,p) for source in self.state['retired'].values()
                 for k,p in source['profiles'].items()]
        selected=sorted(active,key=lambda kv:(-len(kv[1].get('hits',[])),-kv[1].get('steps',0)))[:2]
        selected+=(stopped+retired)[-3:]
        # Keep one source of error feedback: profile-local issue. Expose a
        # compatibility projection as last_issue only for the most recent
        # relevant error, without repeating it inside the same prompt.
        errors=[(k,p['last_error']) for k,p in rows+retired
                if isinstance(p.get('last_error'),dict) and p['last_error'].get('at') is not None]
        latest=max(errors,key=lambda item:item[1]['at'],default=(None,None))
        issue_key,issue=latest
        compact=[adaptive.compact_profile(k,p) for k,p in selected]
        if issue:
            issue={k:v for k,v in issue.items() if k!='at'}
            for row in compact:
                if row['id']==issue_key[:12]:row.pop('error',None)
        return {'attempted':self.state['attempted'],'counts':self.state['counts'],
                'last_issue':issue,
                'generators':len(self.state['sources']),'active_profiles':len(active),
                'retired_generators':len(self.state['retired']),
                'queued_generators':len(self.state['queued']),
                'refresh_reason':adaptive.refresh_reason(self.state),
                'refresh_requests':self.state['refresh_requests'],
                'profiles':compact}

    def note_issue(self,label,kind,info):
        issue={'profile':label,'kind':kind}
        for key in ('reason','error_type','line','input_id'):
            if info.get(key) is not None:issue[key]=str(info[key])[:240]
        text=info.get('stdin',info.get('input_preview'))
        if isinstance(text,str):issue['input_preview']=text[:180]
        if self.adaptive:
            profile=next((p for k,p in self.state['profiles'].items() if k.startswith(label)),None)
            if profile is not None:
                profile['last_error']=dict(issue,at=time.time())
            # Full history remains in the event journal, not a second
            # independently stale error field.
            self.state.pop('last_issue',None)
        else:
            self.state['last_issue']=issue

    def step(self):
        if self._lane is not None:return False
        from .bench import task_samples
        started=time.monotonic()
        if (self.state['attempted']>=self.cfg['background_tests'] or
            started>=self.deadline or not self.remaining()):return False
        runner=next((self.session(sid) for sid in self.remaining() if self.session(sid).available()),None)
        if runner is None:return False
        closed=self.cfg.get("closed_contest",False)
        if (hasattr(runner,'generated') and not closed and not
                (self.task.supplied.get('validator') or runner.generated.get('validator'))):
            return False
        self.observe()
        active=[(k,p) for k,p in self.state['profiles'].items() if not p['stopped']]
        self.state['turn']+=1
        family=None
        pending=self.state.get('pending')
        finite_available=not self.state.get('finite_complete') and (
            not self.adaptive or self.state['finite_attempted']<self.finite_limit)
        if pending:
            label=pending['label']
            family=self.state['profiles'].get(pending.get('profile'))
            cases=[self.store.read_input(self.task.id,h) for h in pending['inputs']]
        elif active and (not finite_available or self.state['turn']%(5 if self.adaptive else 3)):
            # Explore distinct families and seeds; stop spending on fixed
            # prefixes while preserving the original per-task limits.
            if closed:
                priority=lambda item:adaptive.contest_priority(item,active)
            elif self.deep:
                priority=lambda item:adaptive.deep_priority(item,active)
            else:
                priority=adaptive.priority if self.adaptive else lambda item:(item[1]['steps'],item[0])
            key,p=min(active,key=priority)
            try:
                source=(self.folder/'generators'/(p['source']+'.py')).read_text()
                if digest(source)!=p['source']:raise ValueError('source corrupted')
            except (OSError,ValueError):
                p['stopped']='source_corrupted'
                self.note_issue(key[:12],p['stopped'],{'reason':'Saved generator source missing or checksum mismatch'})
                if self.adaptive:
                    self.state['generator_errors']+=1
                    self._record_event('generator_stopped',profile=key,reason=p['stopped'])
                self.save();return True
            if self.adaptive:
                count=1 if p['params'].get('mode')=='stress' else min(self.cfg['background_batch'],4) if p['smoke']<2 else self.cfg['background_batch']
                if self.deep and p['smoke']>=2 and p['params'].get('mode')!='stress':
                    count=max(count,16)
                if p.get('checked') and p.get('elapsed_s',0)/p['checked']>2:count=min(count,2)
                if self.deadline-time.monotonic()<10:count=min(count,1)
            else:
                count=1 if p['smoke']<2 or p['params'].get('mode')=='stress' else self.cfg['background_batch']
            count=min(count,self.cfg['background_tests']-self.state['attempted'],runner.budget()['tests_left'])
            seed=p['seed']
            cases,info=generate(source,seed,count,templates=p['templates'],**p['params'])
            if closed and (self.cancel.is_set() or time.monotonic()>=self.deadline):
                return False
            p['seed']=(seed+(max(1,count) if self.adaptive else 1))%(2**31)
            p['steps']+=1;family=p
            if cases is None:
                p['stopped']='generator_error';p['error']={k:info[k] for k in ('reason','line','error_type') if k in info}
                self.note_issue(key[:12],p['stopped'],info)
                if self.adaptive:
                    self.state['generator_errors']+=1
                    adaptive.record(p,{},0,time.monotonic()-started)
                    self._record_event('generator_stopped',profile=key,reason=p['stopped'],error=p['error'])
                self.save();return True
            if self.adaptive:
                produced=info.get('produced',len(cases))
                unique=info.get('unique',len(set(cases)))
                if type(produced) is int and type(unique) is int and 0<=unique<=produced<=64:
                    p['raw_generated']=p.get('raw_generated',0)+produced
                    p['raw_duplicates']=p.get('raw_duplicates',0)+produced-unique
            label=key[:12]
            pending={'label':label,'profile':key}
        elif finite_available:
            if self.items is None:
                self.items=families(task_samples(self.task))
                if self.cfg.get('structural_search'):
                    from .structural_search import bounded_families
                    from .exhaustive import Family
                    structured=bounded_families(self.task.statement,task_samples(self.task),
                                                limit=64,deadline=self.deadline if closed else None)
                    if closed and self.cfg.get('performance_search'):
                        large=bounded_families(self.task.statement,task_samples(self.task),
                                               performance=True,limit=12,deadline=self.deadline)
                        structured.extend(("large_"+name,size,text) for name,size,text in large)
                    groups={}
                    if closed:
                        from evaluation.external import empty_sequence_boundary
                        boundary=empty_sequence_boundary(self.task.statement)
                        if boundary:
                            groups["empty_sequence"]=[boundary]
                    for name,size,stdin in structured:groups.setdefault(name,[]).append(stdin)
                    self.items=[Family(name,len(items),lambda rank,items=items:items[rank]) for name,items in groups.items()]+self.items
            skip={int(k) for k,v in self.state.get('finite_families',{}).items() if v.get('stopped')} if self.adaptive else set()
            cursor=self.state['finite_cursor']
            screened=Counter()
            prescreen=self.cfg.get('smart_controller') and not hasattr(self.task,'supplied')
            for _ in range(12 if prescreen else 1):
                found,end,complete=next_cases(self.items,cursor,1,skip_slots=skip)
                if not found or not prescreen:break
                from .controller_policy import finite_precheck
                reason=finite_precheck(self.task,self.store,runner.solution,found[0][1])
                if not reason:break
                screened[reason]+=1;cursor=end;found=[]
                if complete or time.monotonic()>=self.deadline:break
            if screened:
                self.state['finite_cursor']=cursor
                totals=Counter(self.state.get('prescreen_counts',{}));totals.update(screened)
                self.state['prescreen_counts']=dict(totals)
                self._record_event('finite_prescreen',counts=dict(screened))
                if not found and not complete:
                    self.save();return time.monotonic()<self.deadline
            if not found:
                self.state['finite_cursor']=end;self.state['finite_complete']=complete
                self.save()
                return bool(active)
            cases=[text for _,text in found];label='finite'
            pending={'label':label,'cursor_after':end,'complete':complete}
            if self.adaptive:pending['finite_slot']=str((found[0][0]-1)%len(self.items))
        else:
            return False
        # Persist the exact unprocessed suffix before judging. An interrupted
        # batch resumes its inputs, not the next seed or a skipped cursor.
        pending['inputs']=[self.store.save_input(self.task.id,s) for s in dict.fromkeys(cases)]
        self.state['pending']=pending
        cases=[self.store.read_input(self.task.id,h) for h in pending['inputs']]
        self.save()
        if time.monotonic()>=self.deadline:
            self.save();return False
        previous_stage=runner.benchmark_stage
        runner.benchmark_stage='background:'+label
        try:
            args={'inputs':[{'stdin':s} for s in cases],'stop_on_hit':False}
            source_meta=self.state.get('source_meta',{}).get(family['source'],{}) if family else {}
            if source_meta.get('rag_source_id') and getattr(runner,'rag_guidance_enabled',False):
                args['rag_source_id']=source_meta['rag_source_id']
            result=runner.call('try_tests',args,origin='auto')
        finally:
            runner.benchmark_stage=previous_stage
        counts=result.get('counts',{})
        novel=0
        if closed:
            observed=self.state.setdefault("first_observations",{})
            for row in result.get("contest_observations",()):
                key=row["solution"]+":"+row["signal"]
                if key not in observed:
                    observed[key]=row["input_id"]
                    novel+=1
            if family:
                family["novel_observations"]=family.get("novel_observations",0)+novel
        checked=min(len(cases),result.get('checked',0))
        self.state['attempted']+=checked;self.state['steps']+=1
        total=Counter(self.state['counts']);total.update(counts);self.state['counts']=dict(total)
        hits=result.get('all_verified_solutions',[])
        if self.adaptive and hits:
            self.state['hit_solutions']=sorted(set(self.state.get('hit_solutions',[]))|set(hits))
        if family:
            c=Counter(family['counts']);c.update(counts);family['counts']=dict(c)
            if result['status']=='budget_exceeded':
                pass  # Preserve the unchecked suffix; not a generator failure.
            elif self.adaptive:
                invalid=result.get('invalid_example',{})
                error={k:str(invalid[k])[:180] for k in ('reason','input_format_hint','input_id') if k in invalid}
                elapsed=time.monotonic()-started
                adaptive.record(family,counts,checked,elapsed,hits,error or None)
                progress=self.state['source_progress'].setdefault(family['source'],{})
                adaptive.record(progress,counts,checked,elapsed,hits)
                if result['status'] in ('tool_error','invalid_tool_call'):
                    family['stopped']='invalid_or_error'
                elif checked:
                    family['smoke']=min(2,family['smoke']+1)
                    family['stopped']=(adaptive.deep_stop_reason(family) if self.cfg.get("local_gpu") else
                                       adaptive.contest_stop(family) if closed else
                                       adaptive.deep_stop_reason(family) if self.deep else adaptive.stop_reason(family))
                related=[p for p in self.state['profiles'].values() if p['source']==family['source']]
                if not self.deep and not self.cfg.get("local_gpu") and adaptive.source_stopped(progress,related):
                    for row in related:
                        if not row.get('stopped'):row['stopped']='source_stagnation'
                if invalid or result['status'] in ('tool_error','invalid_tool_call'):
                    self.note_issue(label,family.get('stopped') or 'invalid_input',invalid or result)
                elif counts.get('valid') and not counts.get('invalid') and not counts.get('unknown'):
                    family.pop('last_error',None)
                if family.get('stopped'):
                    self._record_event('generator_stopped',profile=pending.get('profile'),reason=family['stopped'],
                                       counts=family['counts'],hits=family.get('hits',[]))
            else:
                if (result['status'] in ('tool_error','invalid_tool_call') or
                    counts.get('invalid') or counts.get('unknown') or result.get('invalid_example')):
                    family['stopped']='invalid_or_error'
                    self.note_issue(label,family['stopped'],result.get('invalid_example') or result)
                elif checked and family['smoke']<2:
                    family['smoke']+=1
                elif checked and not counts.get('valid'):
                    family['stopped']='duplicate_only'
        if self.adaptive and label=='finite' and 'finite_slot' in pending:
            self.state['finite_attempted']+=checked
            finite=self.state['finite_families'].setdefault(pending['finite_slot'],{})
            c=Counter(finite.get('counts',{}));c.update(counts);finite['counts']=dict(c)
            adaptive.record(finite,counts,checked,time.monotonic()-started,hits)
            finite['stopped']=(adaptive.contest_stop(finite) if closed else
                               ('finite_family_cap' if finite.get('checked',0)>=128 else adaptive.deep_stop_reason(finite))
                               if self.deep else adaptive.finite_stop(finite))
            if self.state['finite_attempted']>=self.finite_limit:
                self.state['finite_complete']=True
        pending['inputs']=pending['inputs'][checked:]
        if not pending['inputs'] or (family and family['stopped']):
            if label=='finite':
                self.state['finite_cursor']=pending['cursor_after']
                self.state['finite_complete']=pending['complete'] or self.state.get('finite_complete',False)
            self.state.pop('pending',None)
        trace_append(self.folder/'background.jsonl',{'family':label,'origin':'auto',
            'inputs':[digest(s) for s in cases],'status':result['status'],'counts':counts,
            **({'elapsed_s':round(time.monotonic()-started,3),'hits':hits} if self.adaptive else {}),
            **({'distinct_observations':novel} if closed else {})})
        # No console line per candidate. Full background/trace/check journals
        # still exist; print a compact delta every 16 checks, 10 seconds or hit.
        now=time.monotonic()
        last=getattr(self,'_last_console',None)
        if last is None:
            last=(now,self.state['attempted']-checked)
            self._last_console=last
        if hits or self.state['attempted']-last[1]>=16 or now-last[0]>=10:
            totals=self.state['counts']
            self.notify(f"[{self.task.id}] background: {self.state['attempted']} attempts | "
                        f"valid {totals.get('valid',0)}, invalid {totals.get('invalid',0)}, "
                        f"duplicates {totals.get('duplicate',0)} | hits {hits or '-'}")
            self._last_console=(now,self.state['attempted'])
        self.save()
        return result.get('checked',0)>0 or bool(self.deep and family and family.get('stopped'))

    def safe_step(self):
        try:return self.step()
        except Exception as exc:
            trace_append(self.folder/'background.jsonl',{'error':type(exc).__name__})
            return False

    def _refresh_available(self):
        return (self.adaptive and self.cfg['parallel_llms']>=2 and not self.api_error and
                self.state['attempted']<self.cfg['background_tests'] and
                self.state['refresh_requests']<adaptive.MAX_REFRESHES and
                not self.state.get('adaptive_budget_blocked') and
                self.deadline-time.monotonic()>=30 and
                time.time()-self.state['last_refresh_at']>=20 and
                adaptive.refresh_reason(self.state) is not None)

    def refresh_background(self,request):
        if self._lane is not None:return False
        from . import background
        if not self.deep:return False
        return (background.pump(self,request) if self.cfg['parallel_llms']>=2
                else background.refresh(self,request))

    def start_lane(self,request):
        if self.deep and self.cfg.get('checker_workers',1)==2:
            from .stress_lane import StressLane
            self._lane=StressLane(self,request)

    def finish_lane(self,*,allow_requests=True,abort=False):
        lane=self._lane
        if lane is not None:
            self.state=lane.finish(allow_requests=allow_requests,abort=abort)
            self._lane=None

    def close_background(self):
        self.finish_lane(allow_requests=False,abort=True)
        if self.deep:
            from .background import close
            close(self)

    def overlap(self,request,msgs,**kw):
        """One primary request, one independent factory slot, one judge owner."""
        if self._lane is not None:
            return request(msgs,**kw)
        if not self.deep:
            return overlap_chat(request,msgs,work=self.safe_step,**kw)
        from .background import collect,pump
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(request,msgs,**kw)
            while not future.done():
                if self.cfg['parallel_llms']>=2:
                    pump(self,request)
                if future.done():
                    break
                if not self.safe_step():
                    # Poll without joining the other HTTP request.
                    time.sleep(.02)
            response=future.result()
        if self.cfg['parallel_llms']>=2:
            collect(self)
        return response

    def tail(self,request=None):
        if self._lane is not None:
            return self.finish_lane(allow_requests=request is not None)
        if self.deep:
            from .background import tail
            return tail(self,request)
        while time.monotonic()<self.deadline and self.safe_step():pass
        # A final chance only for an idle but still affordable target. Do not
        # run a new model request after global failure or a task deadline.
        if request is not None and self._refresh_available() and self.remaining():
            if self.quick(request,None,refresh_only=True):
                while time.monotonic()<self.deadline and self.safe_step():pass

    def quick(self,request,primary,*,refresh_only=False):
        from .bench import ScopedQuota,quota_for,scope_for,task_context,read_state,search_rounds
        from .loop import run_loop
        if self.cfg['parallel_llms']<2 or self.api_error or self.deadline-time.monotonic()<30:return False
        ids=self.remaining()
        ceiling=getattr(self,'round_ceiling',None)
        if ceiling is None:ceiling=self.cfg['max_rounds']
        primary_id=primary.id if primary is not None else None
        self.observe()
        reason=adaptive.refresh_reason(self.state) if self.adaptive else None
        allow_extra=self._refresh_available()
        if refresh_only and not allow_extra:return False
        # Different underexplored targets are still preferred; adaptive
        # refresh is an opportunity, not a dedicated permanent LLM role.
        ids=sorted(ids,key=lambda sid:(sid==primary_id,search_rounds(self.root,sid)))
        task_state=read_state(self.root,self.task.id)
        ordinary=[];refresh=[]
        for sid in ids:
            rounds=search_rounds(self.root,sid)
            s=self.session(sid,'qwen','quick')
            if not s.available():continue
            # Reserve one ordinary round for the primary already in flight.
            # Adaptive refreshes instead have their own bounded allowance.
            regular_rounds=s.state['rounds']-s.state.get('adaptive_rounds',0)
            regular=(not refresh_only and not s.state['finished'] and regular_rounds<2
                     and rounds+int(sid==primary_id)<ceiling
                     and (sid!=primary_id or (ceiling>1 and len(ids)==1)))
            if regular:
                ordinary.append((sid,s,False))
            elif allow_extra and (refresh_only or ceiling>1):
                refresh.append((sid,s,True))
        for sid,s,extra in ordinary+refresh:
            if sid not in self.remaining():continue
            if extra and not self._refresh_available():continue
            if self.cfg['rag_tests'] and "rag" in task_state.get("auto_completed",[]):
                s.state["auto_rag_replay"]=True
                s.save()
            s.benchmark_context=task_context(self.root,self.task,self.cfg,task_state,sid,self.store,role='quick')
            s.benchmark_context['parallel']=dict(self.summary(),primary_solution_id=primary_id);s.min_request_seconds=15
            if reason:
                s.benchmark_context['adaptive_directive']={
                    'reason':reason,
                    'instruction':'Try a genuinely different legal family based on this code and prior failures. Use a short seed-dependent generator (4-8 complete inputs initially) or a concrete try_tests if more promising. Do not repeat retired families or rewrite the reference.'}
            base=quota_for(self.root,self.task.id,self.cfg,self.quota,sid+':quick')
            limits=dict(base.scopes)
            task_scope=scope_for(self.root,self.task.id)
            limits[task_scope+':quick']={
                'total':max(1,self.cfg['task_total']//3),'output':max(1,self.cfg['task_output']//3)}
            if extra:
                limits[task_scope+':adaptive']={
                    'total':max(1,self.cfg['task_total']//8),
                    'output':max(1,min(3600,self.cfg['task_output']//8))}
            q=ScopedQuota(self.quota,limits)
            def chat(msgs,**kw):
                kw['_deadline']=min(self.deadline,time.monotonic()+30)
                return overlap_chat(request,msgs,work=self.safe_step,**kw)
            prior_requests=s.state.get('api_requests',0)
            prior_rounds=s.state['rounds']
            was_finished=s.state['finished']
            if extra and was_finished:
                s.state['finished']=False;s.save()
            result=run_loop(s,quota=q,chat=chat,max_rounds=s.state['rounds']+1,
                max_tokens=min(self.cfg['max_tokens'],1800) if extra else self.cfg['max_tokens'],
                deadline=self.deadline,allow_rag=self.cfg['rag'],allow_coverage=self.cfg['coverage'],
                allow_diagnostics=self.cfg['diagnostics'],stop_on_candidate=self.cfg['stop_on_candidate'])
            paid=s.state.get('api_requests',0)>prior_requests
            if extra:
                s.state['adaptive_rounds']=s.state.get('adaptive_rounds',0)+max(0,s.state['rounds']-prior_rounds)
                s.save()
            if extra and not paid and was_finished:
                s.state['finished']=True;s.save()
            if self.adaptive and paid and reason:
                self.state['last_refresh_at']=time.time()
                self.state['guided_requests']=self.state.get('guided_requests',0)+1
                if extra:self.state['refresh_requests']+=1
                self._record_event('adaptive_request',solution=sid,reason=reason,extra=extra,
                                   status=result['status'],round=s.state['rounds'])
                self.save()
            self.api_error=result['status']=='api_error';self.observe(s)
            if result['status']=='quota_exceeded':
                if self.adaptive and extra and q.blocked and ':solution:' not in q.blocked:
                    self.state['adaptive_budget_blocked']=q.blocked;self.save()
                    return False
                continue
            return paid
        return False

    def wrap(self,request,session):
        session.stop_paid=lambda:self.api_error
        def chat(msgs,**kw):
            if self.deep:
                response=self.overlap(request,msgs,**kw)
            else:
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
