"""Synthetic agents and an isolated SQLite journal; no live state or services."""
import concurrent.futures
import contextlib
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location('test_activity_store', Path(__file__).resolve().parents[1] / 'thread_activity.py')
activity = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(activity)


FIRST = hashlib.sha256(b'first synthetic assistant response').hexdigest()
SECOND = hashlib.sha256(b'second synthetic assistant response').hexdigest()
THIRD = hashlib.sha256(b'third synthetic assistant response').hexdigest()
FIELDS = {'unread_response', 'recently_completed', 'last_visited_at', 'quiet', 'response_token', 'unread_response_recent'}


def agent(label='one', **changes):
    value = dict(id=hashlib.sha256(label.encode('ascii')).hexdigest(), session='session-' + label,
                 server='example-server', pane='pane-' + label, terminal='terminal-' + label,
                 cli='example-agent', number=1, status='idle', title='Synthetic thread')
    value.update(changes)
    return value


class Journal:
    """Only the existing SubmissionJournal SQLite/lock interface is needed."""
    def __init__(self, root):
        self.path = root / 'journal.sqlite3'
        self.lock = threading.RLock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        return db


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='thread-activity-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root)
        self.now = 100.0
        self.store = activity.Store(self.journal, clock=lambda: self.now)
        self.agent = agent()

    def observe(self, fingerprint=FIRST, target=None, store=None):
        target = self.agent if target is None else target
        return (store or self.store).observe([target], {target['id']: fingerprint})[0]

    def other_store(self, clock=None):
        return activity.Store(Journal(self.root), clock=clock or (lambda: self.now))

    def rows(self):
        with contextlib.closing(self.journal.connect()) as db:
            return [dict(row) for row in db.execute('SELECT * FROM thread_activity ORDER BY thread')]

    def fields(self, value):
        return {name: value[name] for name in FIELDS}

    def test_initial_actual_response_is_unread_and_agents_are_copied(self):
        original = dict(self.agent, unread_response=False, last_visited_at=999, quiet=True,
                        response_token=SECOND)
        result = self.observe(target=original)
        self.assertIsNot(result, original)
        self.assertFalse(original['unread_response'])
        self.assertEqual(original['last_visited_at'], 999)
        self.assertTrue(result['unread_response'])
        self.assertIsNone(result['last_visited_at'])
        self.assertFalse(result['quiet'])
        self.assertRegex(result['response_token'], r'^[0-9a-f]{64}$')
        self.assertNotEqual(result['response_token'], FIRST)
        self.assertEqual(set(result), set(original) | FIELDS)
        self.assertEqual(self.store.visit(self.agent), self.fields(result))

    def test_initial_no_response_then_actual_response(self):
        for target in [self.agent, agent('two')]:
            result = self.store.observe([target], {})[0]
            self.assertEqual(self.fields(result), dict(unread_response=False, last_visited_at=None,
                                                       quiet=False, recently_completed=False, response_token=None, unread_response_recent=False))
            self.assertEqual(self.fields(self.observe(None, target)), self.fields(result))
            self.assertTrue(self.observe(FIRST, target)['unread_response'])

    def test_cross_client_ack_and_durable_restart(self):
        other = self.other_store()
        first = self.observe()
        self.now += 10
        acknowledged = other.visit(self.agent, first['response_token'], visited=True)
        self.assertEqual(set(acknowledged), FIELDS)
        self.assertFalse(acknowledged['unread_response'])
        self.assertEqual(acknowledged['last_visited_at'], 110)
        self.assertEqual(self.fields(self.observe()), acknowledged)
        restarted = self.other_store()
        self.assertEqual(restarted.visit(self.agent), acknowledged)
        self.assertEqual(self.fields(self.observe(store=restarted)), acknowledged)
        self.assertEqual([path.name for path in self.root.iterdir()], ['journal.sqlite3'])

    def test_stale_token_cannot_clear_new_response_or_rearm_read_response(self):
        other = self.other_store()
        first = self.observe()['response_token']
        other.visit(self.agent, first)
        second = self.observe(SECOND)['response_token']
        self.assertNotEqual(first, second)
        self.now += 20
        result = other.visit(self.agent, first, visited=True)
        self.assertTrue(result['unread_response'])
        self.assertEqual(result['response_token'], second)
        self.assertEqual(result['last_visited_at'], 120)
        self.assertFalse(other.visit(self.agent, second)['unread_response'])
        self.assertFalse(self.store.visit(self.agent, first)['unread_response'])
        self.assertFalse(self.observe(SECOND)['unread_response'])
        self.assertTrue(self.observe(THIRD)['unread_response'])

    def test_snapshot_tokens_are_pure_and_late_messages_do_not_regress_response(self):
        first = activity.Store.token_for(self.agent, FIRST)
        self.assertEqual(self.rows(), [])
        with patch.object(self.journal, 'connect', side_effect=AssertionError('No DB access')):
            self.assertEqual(self.store.token_for(self.agent, FIRST), first)
            self.assertIsNone(self.store.token_for(self.agent, None))
        self.assertEqual(self.observe()['response_token'], first)
        second = self.observe(SECOND)['response_token']
        late = activity.Store.token_for(self.agent, FIRST)
        self.assertEqual(late, first)
        self.assertTrue(self.store.visit(self.agent, late)['unread_response'])
        self.assertEqual(self.store.visit(self.agent)['response_token'], second)
        self.assertFalse(self.store.visit(self.agent, self.store.token_for(self.agent, SECOND))['unread_response'])

    def test_none_never_acknowledges_and_visit_is_deliberate(self):
        token = self.observe()['response_token']
        self.now += 10
        result = self.store.visit(self.agent, visited=True)
        self.assertTrue(result['unread_response'])
        self.assertEqual(result['last_visited_at'], 110)
        self.now += 10
        result = self.store.visit(self.agent, token)
        self.assertFalse(result['unread_response'])
        self.assertEqual(result['last_visited_at'], 110)
        self.assertEqual(self.store.visit(self.agent, None), result)

    def test_quiet_boundary_polls_do_not_visit_or_hide_unread(self):
        self.observe()
        self.now = 1899.999
        self.assertFalse(self.observe()['quiet'])
        self.assertIsNone(self.observe()['last_visited_at'])
        self.now = 1900
        result = self.observe()
        self.assertTrue(result['quiet'])
        self.assertTrue(result['unread_response'])
        self.assertTrue(self.store.visit(self.agent)['quiet'])
        result = self.store.visit(self.agent, visited=True)
        self.assertFalse(result['quiet'])
        self.assertTrue(result['unread_response'])
        self.now = 3699.999
        self.assertFalse(self.observe()['quiet'])
        self.now = 3700
        self.assertTrue(self.observe()['quiet'])
        self.assertEqual(self.observe()['last_visited_at'], 1900)

    def test_external_completion_after_an_old_visit_restarts_quiet(self):
        evidence, times = {self.agent['id']:FIRST}, {self.agent['id']:100}
        def poll(): return self.store.observe([self.agent], evidence, times)[0]
        token = poll()['response_token']
        self.store.visit(self.agent, token, visited=True)
        self.now = 20000  # Old visit; a new prompt then arrives outside Harken.
        before = poll()
        self.assertEqual((before['quiet'], before['recently_completed']), (True, False))
        evidence[self.agent['id']] = SECOND; times[self.agent['id']] = 19990
        done = poll()
        self.assertEqual((done['quiet'], done['recently_completed']), (False, True))
        self.assertTrue(done['unread_response_recent'])
        self.assertEqual(done['last_visited_at'], 100, 'A completion is not a visit')
        self.now = 21789.999
        self.assertTrue(poll()['recently_completed'], 'Unchanged polls keep Done')
        self.now = 21790
        after = self.other_store().observe([self.agent], evidence, times)[0]
        self.assertEqual((after['quiet'], after['recently_completed']), (True, False))
        self.assertTrue(after['unread_response_recent'], 'Quiet does not clear or age the dot')
        self.store.visit(self.agent, visited=True)
        returned = poll()
        self.assertEqual((returned['quiet'], returned['recently_completed']), (False, False), 'Late visit is idle')

    def test_visit_after_completion_extends_the_timer_and_reading_keeps_done(self):
        self.now = 10000
        evidence, times = {self.agent['id']:FIRST}, {self.agent['id']:10000}
        def poll(): return self.store.observe([self.agent], evidence, times)[0]
        token = poll()['response_token']
        self.now = 11000
        read = self.store.visit(self.agent, token, visited=True)
        self.assertEqual((read['unread_response'], read['recently_completed']), (False, True))
        self.now = 12799.999
        self.assertTrue(poll()['recently_completed'])
        self.now = 12800
        self.assertTrue(poll()['quiet'])

    def test_old_or_undated_reply_is_never_done(self):
        self.now = 10000
        for name, stamp in [('old', 8200), ('undated', None), ('future', 10001)]:
            target = agent(name)
            result = self.store.observe([target], {target['id']:FIRST}, {target['id']:stamp})[0]
            self.assertEqual((result['quiet'], result['recently_completed']), (False, False), name)

    def test_response_age_boundary_is_separate_from_quiet_and_visits(self):
        self.now=10000
        evidence={self.agent['id']:FIRST};times={self.agent['id']:self.now}
        def poll():return self.store.observe([self.agent],evidence,times)[0]
        first=poll();self.assertTrue(first['unread_response_recent'])
        self.now+=1800
        self.assertTrue(poll()['unread_response_recent'],'30-minute Quiet boundary does not age the unread dot')
        self.assertTrue(poll()['quiet'])
        self.now=17199.999
        self.assertTrue(poll()['unread_response_recent'])
        self.now=17200
        self.assertFalse(poll()['unread_response_recent'],'Exactly 2 hours is older')
        self.assertTrue(poll()['unread_response'])
        self.assertFalse(self.store.visit(self.agent,visited=True)['unread_response_recent'],'Visit never freshens response age')
        self.assertFalse(poll()['quiet'])
        restarted=self.other_store()
        self.assertFalse(restarted.visit(self.agent)['unread_response_recent'])
        times[self.agent['id']]=self.now
        self.assertFalse(poll()['unread_response_recent'],'Same response cannot be freshened by a later poll timestamp')
        evidence[self.agent['id']]=SECOND
        self.assertTrue(poll()['unread_response_recent'],'New response starts its own age')
        token=poll()['response_token']
        self.assertFalse(self.store.visit(self.agent,token)['unread_response_recent'],'Read threads never have recent unread flag')

    def test_old_first_observation_and_unknown_timestamps_are_not_recent(self):
        self.now=10000
        for index,stamp in enumerate([0,2800,None,10001]):
            target=agent('age-'+str(index))
            result=self.store.observe([target],{target['id']:FIRST},{target['id']:stamp})[0]
            self.assertTrue(result['unread_response'])
            self.assertFalse(result['unread_response_recent'])
        target=agent('unknown')
        result=self.store.observe([target],{target['id']:FIRST})[0]
        self.assertFalse(result['unread_response_recent'])
        token=result['response_token'];self.store.visit(target,token)
        result=self.store.observe([target],{target['id']:FIRST},{target['id']:9999})[0]
        self.assertFalse(result['unread_response'],'Age backfill must preserve read state')

    def test_existing_schema_migrates_without_clearing_read_or_visit_state(self):
        token=self.observe()['response_token'];self.store.visit(self.agent,token,visited=True)
        with contextlib.closing(self.journal.connect()) as db,db:
            db.execute('ALTER TABLE thread_activity DROP COLUMN response_at')
        migrated=self.other_store()
        result=migrated.visit(self.agent)
        self.assertFalse(result['unread_response']);self.assertEqual(result['last_visited_at'],100)
        self.assertFalse(result['unread_response_recent'])
        result=migrated.observe([self.agent],{self.agent['id']:FIRST},{self.agent['id']:90})[0]
        self.assertFalse(result['unread_response']);self.assertEqual(result['response_token'],token)
        for stamp in [True,'100',-1,float('inf'),float('nan')]:
            with self.assertRaises(ValueError):migrated.observe([self.agent],{self.agent['id']:SECOND},{self.agent['id']:stamp})

    def test_zero_timestamp_visit_and_clock_rollback_do_not_lose_visit(self):
        self.now = 0
        self.observe()
        self.assertEqual(self.store.visit(self.agent, visited=True)['last_visited_at'], 0)
        self.now = 1800
        self.assertTrue(self.observe()['quiet'])
        self.store.visit(self.agent, visited=True)
        older = self.other_store(clock=lambda: 1700)
        self.assertEqual(older.visit(self.agent, visited=True)['last_visited_at'], 1800)
        self.assertFalse(older.visit(self.agent)['quiet'])

    def test_unknown_or_none_evidence_preserves_both_read_and_unread(self):
        for read in [False, True]:
            with self.subTest(read=read):
                result = self.observe(SECOND if read else FIRST)
                if read:
                    self.store.visit(self.agent, result['response_token'], visited=True)
                before = self.store.visit(self.agent)
                for responses in [{}, {self.agent['id']: None}, {agent('other')['id']: THIRD}]:
                    self.assertEqual(self.fields(self.store.observe([self.agent], responses)[0]), before)

    def test_done_status_number_title_and_user_activity_do_not_rearm(self):
        token = self.observe()['response_token']
        before = self.store.visit(self.agent, token, visited=True)
        for status in ['busy', 'done', 'idle', 'unknown']:
            changed = dict(self.agent, status=status, number=999, title='Renamed', done=True,
                           last_activity=1234567, user_activity={'timestamp': 'later'},
                           unread_response=True, last_visited_at=987, quiet=True, response_token=THIRD)
            for responses in [{self.agent['id']: FIRST}, {}, {self.agent['id']: None}]:
                self.assertEqual(self.fields(self.store.observe([changed], responses)[0]), before)
        self.assertEqual(self.store.visit(dict(self.agent, number=999)), before)

    def test_same_display_number_does_not_share_activity(self):
        other = agent('other', number=self.agent['number'])
        first, second = self.store.observe([self.agent, other],
                                          {self.agent['id']: FIRST, other['id']: FIRST})
        self.assertNotEqual(first['response_token'], second['response_token'])
        self.store.visit(self.agent, first['response_token'], visited=True)
        self.assertTrue(self.store.visit(other, first['response_token'])['unread_response'])
        self.assertIsNone(self.store.visit(other)['last_visited_at'])

    def test_new_session_requires_observe_and_resets_state(self):
        first = self.observe()['response_token']
        self.store.visit(self.agent, first, visited=True)
        replacement = dict(self.agent, session='replacement-session')
        before = self.rows()
        with self.assertRaises(ValueError):
            self.store.visit(replacement, first, visited=True)
        self.assertEqual(self.rows(), before)
        self.now += 50
        reset = self.store.observe([replacement], {})[0]
        self.assertEqual(self.fields(reset), dict(unread_response=False, last_visited_at=None,
                                                  quiet=False, recently_completed=False, response_token=None, unread_response_recent=False))
        with self.assertRaises(ValueError):
            self.store.visit(self.agent, first, visited=True)
        new = self.observe(FIRST, replacement)
        self.assertNotEqual(new['response_token'], first)
        self.assertTrue(self.store.visit(replacement, first)['unread_response'])
        self.assertEqual(len(self.rows()), 1)

    def test_exact_identity_components_are_bound_not_only_session(self):
        for field in ['id', 'server', 'pane', 'terminal', 'cli']:
            with self.subTest(field=field):
                original = agent('binding-' + field)
                first = self.observe(FIRST, original)['response_token']
                self.store.visit(original, first, visited=True)
                value = hashlib.sha256(b'new-id').hexdigest() if field == 'id' else 'replacement-' + field
                replacement = dict(original, **{field: value})
                with self.assertRaises(ValueError):
                    self.store.visit(replacement, first, visited=True)
                reset = self.observe(FIRST, replacement)
                self.assertTrue(reset['unread_response'])
                self.assertIsNone(reset['last_visited_at'])
                self.assertNotEqual(reset['response_token'], first)

    def test_unknown_visit_cannot_initialize_even_with_valid_token(self):
        unknown = agent('unknown')
        token = self.store.token_for(unknown, FIRST)
        for kwargs in [{}, {'visited': True}, {'response_token': token},
                       {'response_token': token, 'visited': True}]:
            with self.assertRaises(ValueError):
                self.store.visit(unknown, **kwargs)
        self.assertEqual(self.rows(), [])

    def test_independent_stores_concurrent_ack_and_observe_keep_visit_and_new_response(self):
        other = self.other_store()
        self.assertIsNot(other.journal.lock, self.journal.lock)
        for index in range(12):
            first = self.observe(FIRST)['response_token']
            self.now += 1
            barrier = threading.Barrier(2)

            def acknowledge():
                barrier.wait(timeout=5)
                return other.visit(self.agent, first, visited=True)

            def observe_new():
                barrier.wait(timeout=5)
                return self.observe(SECOND)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                ack = pool.submit(acknowledge)
                observation = pool.submit(observe_new)
                ack.result(timeout=10)
                second = observation.result(timeout=10)
            result = self.store.visit(self.agent)
            self.assertTrue(result['unread_response'])
            self.assertEqual(result['response_token'], second['response_token'])
            self.assertEqual(result['last_visited_at'], self.now)
            self.assertFalse(other.visit(self.agent, result['response_token'])['unread_response'])
            self.assertFalse(self.store.visit(self.agent, first)['unread_response'])

    def test_concurrent_visits_never_move_timestamp_backwards(self):
        self.observe()
        older = self.other_store(clock=lambda: 150)
        newer = self.other_store(clock=lambda: 200)
        barrier = threading.Barrier(2)

        def visit(store):
            barrier.wait(timeout=5)
            return store.visit(self.agent, visited=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(visit, [older, newer]))
        self.assertEqual(self.store.visit(self.agent)['last_visited_at'], 200)

    def test_identical_polls_and_acknowledgments_do_not_write(self):
        token = self.observe()['response_token']
        self.store.visit(self.agent, token)
        with contextlib.closing(self.journal.connect()) as db, db:
            for operation in ['UPDATE', 'INSERT', 'DELETE']:
                db.execute('CREATE TRIGGER forbid_' + operation + ' BEFORE ' + operation +
                           " ON thread_activity BEGIN SELECT RAISE(ABORT, 'unexpected row write'); END")
        before = self.rows()
        self.now += 10
        for status in ['done', 'busy', 'idle']:
            self.observe(FIRST, dict(self.agent, status=status))
            self.store.observe([self.agent], {})
            self.store.observe([self.agent], {self.agent['id']: None})
            self.store.visit(self.agent)
            self.store.visit(self.agent, token)
            self.store.visit(self.agent, SECOND)
        self.assertEqual(self.rows(), before)
        restarted = self.other_store()
        self.assertFalse(self.observe(store=restarted)['unread_response'])

    def test_heartbeat_is_throttled_and_inactive_rows_are_purged(self):
        inactive = agent('inactive')
        self.observe(None, inactive)
        self.observe()
        self.now = 3699
        self.observe()
        self.assertEqual({row['last_observed'] for row in self.rows()}, {100})
        self.now = 3700
        self.observe()
        rows = {row['thread']: row for row in self.rows()}
        self.assertEqual(rows[self.agent['id']]['last_observed'], 3700)
        self.assertEqual(rows[inactive['id']]['last_observed'], 100)
        self.store.visit(self.agent, self.store.token_for(self.agent, FIRST), visited=True)
        self.now = 100 + activity._RETENTION_SECONDS + 1
        result = self.observe()
        self.assertEqual(len(self.rows()), 1)
        self.assertFalse(result['unread_response'])
        self.assertEqual(result['last_visited_at'], 3700)
        with self.assertRaises(ValueError):
            self.store.visit(inactive, visited=True)
        # Missing purged identities still cannot initialize through visit.
        self.store.observe([], {})
        self.assertEqual(len(self.rows()), 1)

    def test_purge_rollback_does_not_defer_the_next_purge(self):
        self.observe(None, agent('inactive'))
        self.now += activity._RETENTION_SECONDS + 1
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute("CREATE TRIGGER fail_purge BEFORE DELETE ON thread_activity "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic private path'); END")
        with self.assertRaises(activity.StorageUnavailable):
            self.observe()
        self.assertEqual(len(self.rows()), 1)
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TRIGGER fail_purge')
        self.observe()
        self.assertEqual([row['thread'] for row in self.rows()], [self.agent['id']])

    def test_only_hashed_binding_and_opaque_response_persisted(self):
        self.observe()
        row = self.rows()[0]
        self.assertRegex(row['binding'], r'^[0-9a-f]{64}$')
        self.assertNotIn(self.agent['session'], repr(row))
        for name in ['server', 'pane', 'terminal', 'cli']:
            self.assertNotIn(self.agent[name], repr(row))
        self.assertNotIn(FIRST, repr(row))
        self.assertEqual(set(row), {'thread', 'binding', 'first_seen', 'last_observed',
                                    'last_visited_at', 'response_token', 'unread_response', 'response_at'})

    def test_validation_of_ids_sessions_components_and_duplicate_ids(self):
        invalid = [None, [], {}, {'id': self.agent['id']}, {'session': 'valid'}]
        for value in [None, 1, True, [], {}, '', 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64,
                      '../not-an-id', 'a' * 64 + '\n']:
            invalid.append(dict(self.agent, id=value))
        for field in ['session', 'server', 'pane', 'terminal', 'cli']:
            for value in [None, 1, True, [], '', '   ', 'line\nvalue', 'nul\0value', '\x7f',
                          '\ud800', 'x' * 4097]:
                invalid.append(dict(self.agent, **{field: value}))
        for value in invalid:
            with self.subTest(agent=repr(value)):
                for call in [lambda: self.store.observe([value], {}),
                             lambda: self.store.visit(value, visited=True),
                             lambda: self.store.token_for(value, FIRST)]:
                    with self.assertRaises(ValueError):
                        call()
        with self.assertRaises(ValueError):
            self.store.observe([self.agent, dict(self.agent, session='other')], {})
        self.assertEqual(self.rows(), [])

    def test_validation_of_evidence_and_visit_parameters_is_atomic(self):
        self.observe()
        before = self.rows()
        invalid_hex = [True, 1, [], {}, '', 'x' * 64, 'A' * 64, 'a' * 63, 'a' * 64 + '\n']
        for value in invalid_hex:
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError):
                    self.store.observe([self.agent], {self.agent['id']: value})
                with self.assertRaises(ValueError):
                    self.store.visit(self.agent, value, visited=True)
                with self.assertRaises(ValueError):
                    self.store.token_for(self.agent, value)
        for evidence in [None, [], '', {1: FIRST}, {'invalid': FIRST}, {agent('other')['id']: 'invalid'}]:
            with self.assertRaises(ValueError):
                self.store.observe([self.agent], evidence)
        for agents in [None, {}, self.agent, 'invalid']:
            with self.assertRaises(ValueError):
                self.store.observe(agents, {})
        for visited in [None, 1, 0, '', [], {}]:
            with self.assertRaises(ValueError):
                self.store.visit(self.agent, visited=visited)
        self.assertEqual(self.rows(), before)

    def test_clock_validation_before_mutation(self):
        self.observe()
        before = self.rows()
        for value in [None, True, '100', -1, float('nan'), float('inf'), -float('inf'), 10 ** 1000]:
            with self.subTest(clock=repr(value)):
                with self.assertRaises(ValueError):
                    activity.Store(self.journal, clock=lambda: value)
                with patch.object(self.store, 'clock', return_value=value):
                    with self.assertRaises(ValueError):
                        self.observe(SECOND)
                    with self.assertRaises(ValueError):
                        self.store.visit(self.agent, visited=True)
                self.assertEqual(self.rows(), before)
        with self.assertRaises(ValueError):
            activity.Store(self.journal, clock=None)

    def test_invalid_later_agent_prevents_partial_observation(self):
        self.observe()
        before = self.rows()
        with self.assertRaises(ValueError):
            self.store.observe([self.agent, dict(agent('two'), session=None)], {self.agent['id']: SECOND})
        self.assertEqual(self.rows(), before)

    def test_database_batch_and_session_reset_failures_roll_back(self):
        token = self.observe()['response_token']
        self.store.visit(self.agent, token, visited=True)
        before = self.rows()
        second = agent('two')
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute("CREATE TRIGGER fail_second BEFORE INSERT ON thread_activity WHEN NEW.thread='" +
                       second['id'] + "' BEGIN SELECT RAISE(ABORT, 'synthetic/private/path'); END")
        with self.assertRaises(activity.StorageUnavailable) as caught:
            self.store.observe([dict(self.agent, session='new-session'), second],
                               {self.agent['id']: SECOND, second['id']: FIRST})
        self.assertEqual(str(caught.exception), 'Activity storage is unavailable')
        self.assertEqual(self.rows(), before)
        self.assertFalse(self.store.visit(self.agent)['unread_response'])

    def test_post_write_visit_failure_rolls_back_ack_and_visit(self):
        token = self.observe()['response_token']
        before = self.rows()
        save = self.store._save

        def fail_after_save(db, row):
            save(db, row)
            raise sqlite3.OperationalError('synthetic/private/path')

        self.now += 10
        with patch.object(self.store, '_save', side_effect=fail_after_save):
            with self.assertRaises(activity.StorageUnavailable) as caught:
                self.store.visit(self.agent, token, visited=True)
        self.assertEqual(str(caught.exception), 'Activity storage is unavailable')
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.other_store().visit(self.agent)['unread_response'])


if __name__ == '__main__':
    unittest.main()
