"""Synthetic native ownership and last-known scheduler continuity, no live calls."""
from concurrent.futures import Future
from datetime import datetime, timezone, timedelta
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('loop_index_server',Path(__file__).resolve().parents[1]/'server.py')
server=importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

def agent():
    return dict(id='a'*64,server='fixture',pane='w1:p1',terminal='term_'+'a'*12,
                session='10000000-0000-4000-8000-000000000001',cli='claude',status='done')

def fields(count=1,age=0,verified=True):
    return dict(pending=count>0,count=count,verified=verified,
                observed_at=(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat())

def observation(value=None,state='observed',owner=(123,900)):
    return dict(state=state,fields=value or {},owner=owner)

def metadata(a):
    return dict(agent='claude',pane_id=a['pane'],terminal_id=a['terminal'],
                agent_session={'kind':'id','value':a['session']})

class BindingTests(unittest.TestCase):
    def setUp(self):
        gate=patch.object(server.loop_status,'has_snapshot',return_value=True)
        gate.start();self.addCleanup(gate.stop)
        self.preflight=server.loop_status.has_snapshot
        native=patch.object(server.loop_status,'_proc',return_value={'native':True,'start':900,'route':{'HERDR_SESSION':'fixture','HERDR_PANE_ID':'w1:p1','HERDR_SOCKET_PATH':'/fixture/herdr.sock'}})
        self.native=native.start();self.addCleanup(native.stop)

    def query(self,a,processes=None):
        def run(*args):
            if 'process-info' in args:
                return {'process_info':{'pane_id':a['pane'],'foreground_processes':processes if processes is not None else [{'name':'claude','pid':123}]}}
            return {'agent':metadata(a)}
        return run

    def test_no_snapshot_and_no_prior_owner_skips_native_queries(self):
        self.preflight.return_value=False
        with patch.object(server,'run',side_effect=AssertionError('No native lookup')) as query:
            self.assertEqual(server.live_loop_status(agent(),'/private/state')['state'],'unknown')
        query.assert_not_called()

    def test_identity_surrounds_reader_and_status_unchanged(self):
        a=agent();value=fields(age=3600,verified=False)
        raw='123 (claude) S 1 '+' '.join(['0']*17)+' 900 0'
        with patch.object(server,'run',side_effect=self.query(a)),patch.object(server.Path,'read_text',return_value=raw),patch.object(server,'transcript',return_value=Path('/fixture/session.jsonl')),patch.object(server.loop_status,'read_loop_observation',return_value={'state':'observed','fields':value}) as reader:
            self.assertEqual(server.live_loop_status(a,'/private/state'),observation(value))
        self.assertEqual(reader.call_args.args[:2],(a,123))
        self.assertEqual(reader.call_args.kwargs['transcript_path'],Path('/fixture/session.jsonl'))
        self.assertEqual(reader.call_args.kwargs['socket_path'],'/fixture/herdr.sock')
        self.assertEqual(a['status'],'done')

    def test_replacement_resets_but_ambiguous_metadata_is_unknown(self):
        a=agent()
        with patch.object(server,'run',return_value={'agent':{**metadata(a),'terminal_id':'term_new'}}):
            self.assertEqual(server.live_loop_status(a,'/private/state')['state'],'reset')
        with patch.object(server,'run',return_value={'agent':{}}):
            self.assertEqual(server.live_loop_status(a,'/private/state')['state'],'unknown')
        with patch.object(server,'run',side_effect=self.query(a,[{'name':'claude','pid':1},{'name':'claude','pid':2}])):
            self.assertEqual(server.live_loop_status(a,'/private/state')['state'],'unknown')
        self.assertEqual(server.live_loop_status({**a,'cli':'codex'},'/private/state')['state'],'reset')

    def test_lifecycle_reset_is_read_even_when_transcript_unavailable(self):
        a=agent();raw='123 (claude) S 1 '+' '.join(['0']*17)+' 900 0'
        with patch.object(server,'run',side_effect=self.query(a)),patch.object(server.Path,'read_text',return_value=raw),patch.object(server,'transcript',side_effect=ValueError('Unavailable')),patch.object(server.loop_status,'read_loop_observation',return_value={'state':'reset','fields':{}}) as reader:
            self.assertEqual(server.live_loop_status(a,'/private/state')['state'],'reset')
        self.assertIsNone(reader.call_args.kwargs['transcript_path'])

    def test_known_owner_is_checked_when_snapshot_unavailable(self):
        self.preflight.return_value=False
        for changed in [FileNotFoundError(), '123 (claude) Z 1 '+' '.join(['0']*17)+' 900 0', '123 (claude) S 1 '+' '.join(['0']*17)+' 901 0']:
            with patch.object(server.Path,'read_text',side_effect=changed if isinstance(changed,Exception) else None,return_value=changed if isinstance(changed,str) else ''),patch.object(server,'run') as query:
                self.assertEqual(server.live_loop_status(agent(),'/private/state',(123,900))['state'],'reset')
            query.assert_not_called()

class FakePool:
    def __init__(self):self.calls=[]
    def submit(self,fn,*args):
        future=Future();self.calls.append((fn,args,future));return future
    def shutdown(self,**kwargs):pass

class IndexTests(unittest.TestCase):
    def setUp(self):
        self.pool=FakePool()
        with patch.object(server,'ThreadPoolExecutor',return_value=self.pool):self.index=server.LoopStatusIndex('/private/state')
        self.addCleanup(self.index.close)
        self.a=agent();self.key=tuple(self.a[k] for k in ('id','server','pane','terminal','session'))

    def deliver(self,value,state='observed',owner=(123,900)):
        self.index.cache.pop(self.key,None)
        self.index.decorate([self.a])
        self.pool.calls[-1][2].set_result((observation(value,state,owner),server.time.monotonic()))
        return self.index.decorate([self.a])[0]

    def test_stale_pending_survives_multiple_cycles_then_verified_empty_clears(self):
        self.assertNotIn('loop_status',self.index.decorate([self.a])[0])
        self.pool.calls[-1][2].set_result((observation(fields()),server.time.monotonic()))
        first=self.index.decorate([self.a])[0]
        self.assertTrue(first['loop_status']['verified'])
        self.assertEqual(first['status'],'done')
        for age in (31,301,601,3600):
            self.index.cache[self.key]=(fields(age=age),server.time.monotonic()-10)
            for status in ('working','done','idle'):
                row=self.index.decorate([{**self.a,'status':status}])[0]
                self.assertTrue(row['loop_status']['pending']);self.assertFalse(row['loop_status']['verified'])
                self.assertEqual(row['status'],status)
        self.pool.calls[-1][2].set_result((observation(fields(0)),server.time.monotonic()))
        self.assertFalse(self.index.decorate([self.a])[0]['loop_status']['pending'])

    def test_unknown_and_failures_keep_last_known_but_reset_clears(self):
        known=fields(age=300,verified=False)
        self.deliver(known)
        self.index.cache[self.key]=(known,server.time.monotonic()-10)
        self.index.decorate([self.a]);self.pool.calls[-1][2].set_exception(OSError('Synthetic unavailable'))
        row=self.index.decorate([self.a])[0]
        self.assertEqual(row['loop_status'],known)
        self.index.cache[self.key]=(known,server.time.monotonic()-10)
        self.index.decorate([self.a]);self.pool.calls[-1][2].set_result((observation(state='reset',owner=None),server.time.monotonic()))
        self.assertNotIn('loop_status',self.index.decorate([self.a])[0])

    def test_aged_authoritative_zero_replaces_older_positive(self):
        self.index.cache[self.key]=(fields(age=600,verified=False),server.time.monotonic()-10)
        self.index.decorate([self.a]);self.pool.calls[-1][2].set_result((observation(fields(0,age=300,verified=False)),server.time.monotonic()))
        self.assertFalse(self.index.decorate([self.a])[0]['loop_status']['pending'])

    def test_partial_discovery_does_not_erase_last_known_owner(self):
        known=fields(age=600,verified=False)
        self.deliver(known)
        partial=server.thread_registry.Discovery([],complete=False)
        self.index.decorate(partial)
        self.assertEqual(self.index.cache[self.key][0],known)
        self.assertEqual(self.index.owners[self.key],(123,900))
        self.assertEqual(self.index.decorate([self.a])[0]['loop_status'],known)

    def test_complete_disappearance_discards_inflight_old_owner_sample(self):
        self.index.decorate([self.a])
        old=self.pool.calls[-1][2]
        old.set_running_or_notify_cancel()
        self.index.decorate([])
        self.assertNotIn(self.key,self.index.pending)
        self.index.decorate([self.a])
        old.set_result((observation(fields()),server.time.monotonic()))
        self.assertNotIn('loop_status',self.index.decorate([self.a])[0])
        self.pool.calls[-1][2].set_result((observation(fields(0),owner=(456,1000)),server.time.monotonic()))
        self.assertFalse(self.index.decorate([self.a])[0]['loop_status']['pending'])

    def test_exact_binding_provider_and_malformed_isolation(self):
        known=fields()
        self.deliver(known)
        for change in ({'session':'20000000-0000-4000-8000-000000000001'},{'terminal':'new'},{'cli':'codex','loop_status':known}):
            self.assertNotIn('loop_status',self.index.decorate([{**self.a,**change}])[0])
        for bad in [fields(count=True),{**known,'count':51},{**known,'verified':1},{**known,'extra':'no'},fields(age=-60)]:
            self.index.cache[self.key]=(bad,server.time.monotonic())
            self.assertNotIn('loop_status',self.index.decorate([self.a])[0])

if __name__=='__main__':unittest.main()
