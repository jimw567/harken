"""Synthetic landed snapshots only; no dashboard, network or source discovery."""
import copy
from datetime import datetime, timedelta, timezone
from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('connector_server', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
connector = server.connectors


def recent_row(section, number=41, *, merged_at=None, tracked_at=None):
    source = datetime.fromisoformat(section['updated_at'].replace('Z', '+00:00'))
    merged = merged_at if merged_at is not None else source - timedelta(hours=1)
    tracked = tracked_at if tracked_at is not None else merged - timedelta(days=7)
    return {'number':number, 'url':'https://' + section['repository'] + '/pull/' + str(number),
            'title':'Synthetic merged change', 'author':'contributor', 'base':'main',
            'merged_at':merged.isoformat(), 'tracked_at':tracked.isoformat()}


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.inbox = self.root / 'inbox'
        self.inbox.mkdir(mode=0o700)
        self.project = self.inbox / 'example'
        self.project.mkdir(mode=0o700)
        self.path = self.project / 'prs.json'
        self.config = self.root / 'connectors.json'
        self.settings = {'inbox': str(self.inbox), 'projects': [
            {'root': '/work/example', 'key': 'example', 'repository': 'github.com/example/project'}]}
        self.blob = {'schema_version': 1, 'repository': 'github.com/example/project',
                     'updated_at': datetime.now(timezone.utc).isoformat(), 'stale': False,
                     'items': [{'number': 42, 'url': 'https://github.com/example/project/pull/42',
                                'title': 'Synthetic <img src=x> & title', 'state': 'OPEN',
                                'review': 'pending 0/1', 'ci': 'running', 'p0': True}]}
        self.write_config()
        self.publish()
        self.reader = connector.ProjectPRs(self.config)

    def write_config(self):
        self.config.write_text(json.dumps(self.settings))
        self.config.chmod(0o600)

    def publish(self):
        temporary = self.project / 'next.json'
        temporary.write_text(json.dumps(self.blob))
        temporary.chmod(0o600)
        os.replace(temporary, self.path)

    def read(self):
        return self.reader.read('/work/example/src')

    def test_overlapping_reads_are_not_reported_as_an_outage(self):
        # Two clients can poll together. The second waits for the short read.
        entered, waiting = threading.Event(), threading.Event()
        original = connector.read_fd

        def slow(*args):
            entered.set()
            waiting.wait(5)
            return original(*args)

        results = []

        def listing():
            revisions = {}
            self.reader.summaries(['/work/example/src'], revisions=revisions)
            results.append(revisions['/work/example/src'][0][1])

        with patch.object(connector, 'read_fd', side_effect=slow):
            first = threading.Thread(target=listing)
            second = threading.Thread(target=listing)
            first.start()
            self.assertTrue(entered.wait(5))
            second.start()
            second.join(0.05)  # Let the second reader meet the held lock.
            waiting.set()
            first.join(5)
            second.join(5)
        self.assertEqual(results, ['ok', 'ok'])

    def test_bound_next_step_is_optional_fresh_and_literal(self):
        row = self.blob['items'][0]
        now = datetime.fromisoformat(self.blob['updated_at'])
        step = dict(label='Check replies', role='reviewing', needs_me=True,
                    detail='Literal <b>fact</b>', secondary=['Check CI'], head_sha='a'*40)
        row.update(viewer_is_author=False, viewer_is_reviewer=True, head_sha='a'*40,
                   author='contributor', base='main', next_step=step, attention_fields=['my_review', 'ci'],
                   next_step_expires_at=int(now.timestamp()) + 300)
        self.publish()
        result = self.read()['items'][0]
        self.assertEqual(result['next_step'], step)
        self.assertIs(result['viewer_is_reviewer'], True)
        for changes in [dict(stale=True), dict(truncated=True), {}]:
            at = now if changes else now + timedelta(seconds=300)
            result = connector.validate_snapshot(self.blob | changes, self.blob['repository'], now=at)
            self.assertNotIn('next_step', result['items'][0])
            self.assertNotIn('next_step_expires_at', result['items'][0])
            self.assertEqual(result['items'][0]['attention_fields'], ['ci'])
        self.path.unlink()
        self.assertNotIn('next_step', self.read()['items'][0])
        for changes in [dict(state='DRAFT'), dict(viewer_is_author=True), dict(viewer_is_reviewer=1),
                        dict(viewer_is_reviewer=False), dict(next_step_expires_at=True),
                        dict(next_step_expires_at=int(now.timestamp())+7201), dict(base=''),
                        *(dict(next_step=step | bad) for bad in [dict(head_sha='b'*40), dict(role='mine'),
                          dict(needs_me=1), dict(label=' '), dict(detail='a'*2001), dict(secondary=[''] ),
                          dict(secondary=['a']*17), dict(command='ignored')])]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                connector.validate_snapshot(self.blob | {'items':[row | changes]}, self.blob['repository'], now=now)
        del row['next_step']
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'], now=now)
        del row['next_step_expires_at']
        self.assertTrue(connector.validate_snapshot(self.blob, self.blob['repository'])['items'][0]['viewer_is_reviewer'])

    def test_disabled_and_unmapped_have_no_source_reads(self):
        with patch.object(connector.os, 'open', side_effect=AssertionError('No inbox read')):
            self.assertEqual(connector.ProjectPRs().read('/work/example')['status'], 'disabled')
            self.assertEqual(self.reader.read('/work/example-other')['status'], 'unmapped')
            self.assertEqual(self.reader.read('relative')['status'], 'unmapped')

    def test_normalized_snapshot_fields_only_and_no_side_effects(self):
        self.blob['private_source_path'] = '/not/returned'
        self.blob['items'][0]['collector_command'] = 'must never run'
        self.publish()
        original = self.path.read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No subprocess')):
            result = self.read()
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['items'][0]['number'], 42)
        self.assertEqual(result['items'][0]['title'], self.blob['items'][0]['title'])
        self.assertTrue(result['items'][0]['p0'])
        self.assertNotIn('private_source_path', result)
        self.assertNotIn('collector_command', result['items'][0])
        self.assertNotIn(str(self.inbox), json.dumps(result))
        self.assertEqual(original, self.path.read_bytes())

    def test_producer_change_versions_are_validated_not_inferred(self):
        self.blob['change_tracking']={'generation':'a'*32,'version':7}
        self.blob['items'][0]['field_versions']={'review':5,'ci':7,'title':1}
        self.publish();result=self.read()
        self.assertEqual(result['change_tracking'],self.blob['change_tracking'])
        self.assertEqual(result['items'][0]['field_versions'],{'review':5,'ci':7,'title':1})
        before=self.path.read_bytes();self.reader.summaries(['/work/example','/work/example/src'])
        self.assertEqual(self.path.read_bytes(),before)
        for tracking in ({'generation':'bad','version':7},{'generation':'a'*32,'version':True},
                         {'generation':'a'*32,'version':0},{'generation':'a'*32,'version':9007199254740992}):
            bad=copy.deepcopy(self.blob);bad['change_tracking']=tracking
            with self.assertRaises(ValueError):connector.validate_snapshot(bad,self.blob['repository'])
        for versions in ({'ci':8},{'ci':True},{'ci':0},{'unknown':1},[],None):
            bad=copy.deepcopy(self.blob);bad['items'][0]['field_versions']=versions
            with self.assertRaises(ValueError):connector.validate_snapshot(bad,self.blob['repository'])
        bad=copy.deepcopy(self.blob);del bad['change_tracking']
        with self.assertRaises(ValueError):connector.validate_snapshot(bad,self.blob['repository'])
        self.blob.pop('change_tracking');self.blob['items'][0].pop('field_versions');self.publish()
        self.assertNotIn('change_tracking',self.read(),'Legacy snapshots remain unchanged without fabricated markers')

    def test_attention_fields_are_explicit_producer_metadata(self):
        for fields in ([], ['review'], ['merge'], ['my_review', 'ci'], ['review', 'my_review', 'ci'],
                       ['review', 'my_review', 'ci', 'merge']):
            self.blob['items'][0]['attention_fields'] = fields
            self.publish()
            self.assertEqual(self.read()['items'][0]['attention_fields'], fields)
        for fields in (None, False, 'review', {}, ['title'], ['review', 'review'], [True], [[]], ['ci'] * 4):
            bad = copy.deepcopy(self.blob)
            bad['items'][0]['attention_fields'] = fields
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, self.blob['repository'])
        self.blob['items'][0]['attention_fields'] = ['review']
        self.publish()
        last_good = self.read()
        self.blob['items'][0]['attention_fields'] = ['typo']
        self.publish()
        invalid = self.read()
        self.assertEqual(invalid['status'], 'unavailable')
        self.assertEqual(invalid['items'], last_good['items'], 'Invalid attention cannot replace a valid alert with quiet data')
        del self.blob['items'][0]['attention_fields']
        self.publish()
        self.assertNotIn('attention_fields', self.read()['items'][0])

    def test_recently_merged_optional_legacy_and_passive_exact_rows(self):
        self.assertEqual(self.read()['recently_merged'], [])
        self.assertEqual(connector.ProjectPRs().read('/work/example')['recently_merged'], [])
        self.assertEqual(self.reader.read('/unmapped')['recently_merged'], [])
        row = recent_row(self.blob)
        row.update(title='  Synthetic\n title\x00\t <img src=x>  ', author='author\x7f name', base=' main\t ')
        self.blob['recently_merged'] = [row]
        self.publish()
        before = self.path.read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No discovery or repository operations')):
            result = self.read()
        expected = {**row, 'title':'Synthetic title <img src=x>', 'author':'author name', 'base':'main'}
        self.assertEqual(result['recently_merged'], [expected])
        self.assertEqual(set(result['recently_merged'][0]), connector.RECENT_MERGE_FIELDS)
        self.assertEqual(result['items'][0]['number'], 42)
        self.assertEqual(result['updated_at'], self.blob['updated_at'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn(str(self.inbox), json.dumps(result))
        self.blob['recently_merged'] = []
        self.publish()
        self.assertEqual(self.read()['recently_merged'], [])
        del self.blob['recently_merged']
        self.publish()
        self.assertEqual(self.read()['recently_merged'], [])

    def test_recently_merged_rows_require_exact_keys_and_bounded_clean_text(self):
        self.blob['recently_merged'] = [recent_row(self.blob)]
        original = copy.deepcopy(self.blob)
        for key in connector.RECENT_MERGE_FIELDS:
            bad = copy.deepcopy(original)
            del bad['recently_merged'][0][key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for key in ('state', 'head_sha', 'viewer_is_author', 'field_versions', 'attention_fields',
                    'actions', 'updated_fields', 'handled_version', 'title_links', 'extra'):
            bad = copy.deepcopy(original)
            bad['recently_merged'][0][key] = []
            with self.subTest(extra=key), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for key, limit in (('title', 500), ('author', 100), ('base', 100)):
            for value in (None, True, 1, float('nan'), [], {}, 'x' * (limit + 1)):
                bad = copy.deepcopy(original)
                bad['recently_merged'][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    connector.validate_snapshot(bad, bad['repository'])
            self.blob['recently_merged'][0][key] = 'x' * limit
        result = connector.validate_snapshot(self.blob, self.blob['repository'])
        self.assertEqual(result['recently_merged'], self.blob['recently_merged'])
        self.assertIsNot(result['recently_merged'][0], self.blob['recently_merged'][0])
        self.assertEqual(original['recently_merged'][0], recent_row(original))

    def test_recently_merged_list_numbers_urls_and_collisions_are_strict(self):
        row = recent_row(self.blob)
        original = copy.deepcopy(self.blob)
        for value in (None, True, 1, float('nan'), '', {}, [None], [True], [[]], [row] * 101, [row, row]):
            bad = {**original, 'recently_merged':value}
            with self.subTest(value=value), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for number in (None, True, False, 0, -1, 41.0, float('nan'), '41', [], {}, 10000000000):
            bad = {**original, 'recently_merged':[{**row, 'number':number}]}
            with self.subTest(number=number), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        urls = [None, True, 41, [], {}, 'http://github.com/example/project/pull/41',
                'https://other.example/example/project/pull/41', 'https://github.com/example/other/pull/41',
                'https://u:p@github.com/example/project/pull/41', 'https://github.com:443/example/project/pull/41',
                'https://github.com/example/project/pull/41?x=1', 'https://github.com/example/project/pull/41#x',
                'https://github.com/example/project/pull/41/', 'https://github.com/example/project/pull/0',
                'https://github.com/example/project/pull/42', 'https://github.com/example/project/pull/041',
                'https://github.com/example/project/pull/%34%31', 'https://github.com/example/project/pull/41\n',
                'https://github.com\\@evil.example/example/project/pull/41', 'javascript:alert(1)']
        for url in urls:
            bad = {**original, 'recently_merged':[{**row, 'url':url}]}
            with self.subTest(url=url), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        alias = {**row, 'url':'https://GitHub.com/EXAMPLE/PROJECT/pull/41'}
        self.blob['recently_merged'] = [alias]
        self.assertEqual(connector.validate_snapshot(self.blob, self.blob['repository'])['recently_merged'], [alias])
        self.blob['recently_merged'].append(row)
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'])
        self.blob['recently_merged'] = [recent_row(self.blob, 42)]
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'])

    def test_recently_merged_explicit_timestamps_source_order_offsets_and_boundaries(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        self.blob['updated_at'] = now.isoformat()
        for offset in (timedelta(), timedelta(hours=-7), timedelta(hours=5, minutes=30)):
            zone = timezone(offset)
            for age in (timedelta(), timedelta(hours=72)):
                merged = (now - age).astimezone(zone)
                self.blob['recently_merged'] = [recent_row(self.blob, merged_at=merged, tracked_at=merged)]
                self.blob['updated_at'] = now.astimezone(zone).isoformat()
                with self.subTest(offset=offset, age=age):
                    result = connector.validate_snapshot(self.blob, self.blob['repository'], now=now)
                    self.assertEqual(result['recently_merged'], self.blob['recently_merged'])
                    self.assertEqual(connector.current_recent_merges(result, now)['recently_merged'], self.blob['recently_merged'])
        self.blob['updated_at'] = now.isoformat()
        self.blob['recently_merged'] = [recent_row(self.blob, merged_at=now, tracked_at=now)]
        for key in ('merged_at', 'tracked_at', 'updated_at'):
            for value in (None, True, 1, float('nan'), [], {}, '', 'NaN', '2026-12-20',
                          '2026-12-20T12:00:00', '2026-12-20 12:00:00Z', '20261220T120000Z',
                          '2026-12-20T12:00:00+24:00', '2026-12-20T12:00:00+00:60',
                          '2026-12-20T12:00:00+00:00:01', '2026-12-20T12:00:00Z\n',
                          '2026-13-20T12:00:00Z', '2026-12-20T12:00:60Z', 'x' * 81):
                bad = copy.deepcopy(self.blob)
                (bad if key == 'updated_at' else bad['recently_merged'][0])[key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    connector.validate_snapshot(bad, bad['repository'], now=now)
        for merged, tracked in ((now + timedelta(microseconds=1), now),
                                (now, now + timedelta(microseconds=1)),
                                (now - timedelta(hours=72, microseconds=1), now - timedelta(days=4))):
            self.blob['recently_merged'] = [recent_row(self.blob, merged_at=merged, tracked_at=tracked)]
            with self.subTest(merged=merged, tracked=tracked), self.assertRaises(ValueError):
                connector.validate_snapshot(self.blob, self.blob['repository'], now=now)
        self.blob['recently_merged'] = []
        self.blob['updated_at'] = (now + timedelta(microseconds=1)).isoformat()
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'], now=now)
        # Legacy future snapshots retain their existing stale-only contract when history is absent.
        del self.blob['recently_merged']
        connector.validate_snapshot(self.blob, self.blob['repository'], now=now)

    def test_recently_merged_source_valid_but_expired_at_read_is_filtered(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        self.blob['updated_at'] = (now - timedelta(days=4)).isoformat()
        self.blob['recently_merged'] = [recent_row(self.blob)]
        self.publish()
        with patch.object(connector, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertEqual(connector.validate_snapshot(self.blob, self.blob['repository'])['recently_merged'],
                             self.blob['recently_merged'], 'Source-time validation is distinct from display-time expiry')
            result = self.read()
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['recently_merged'], [])
        self.assertEqual(result['updated_at'], self.blob['updated_at'])
        self.assertEqual(self.reader.counts(['/work/example']), {'/work/example':1})

    def test_recently_merged_read_and_last_good_expire_without_renewal(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        self.blob['updated_at'] = now.isoformat()
        self.blob['recently_merged'] = [recent_row(self.blob, merged_at=now - timedelta(hours=71))]
        self.publish()
        with patch.object(connector, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            good = self.read()
            self.assertEqual(good['recently_merged'], self.blob['recently_merged'])
            clock.now.return_value = now + timedelta(hours=1)
            self.assertEqual(self.read()['recently_merged'], self.blob['recently_merged'], '72h boundary is inclusive')
            clock.now.return_value += timedelta(microseconds=1)
            expired = self.read()
            self.assertEqual(expired['recently_merged'], [])
            self.assertEqual(expired['snapshot_id'], good['snapshot_id'])
            self.assertEqual(expired['updated_at'], good['updated_at'])
            # Re-seed the cache from a valid past read to independently exercise all fallback paths.
            clock.now.return_value = now
            self.assertEqual(self.read()['recently_merged'], good['recently_merged'])
            clock.now.return_value = now + timedelta(hours=1, microseconds=1)
            self.path.unlink()
            for payload in (None, '{"schema_version":', json.dumps({**self.blob, 'recently_merged':[{}]})):
                if payload is not None:
                    self.path.write_text(payload)
                    self.path.chmod(0o600)
                result = self.read()
                self.assertEqual(result['status'], 'unavailable')
                self.assertEqual(result['recently_merged'], [])
                self.assertEqual(result['items'], good['items'])
                self.assertEqual(result['updated_at'], good['updated_at'])
                self.assertEqual(result['snapshot_id'], good['snapshot_id'])
            self.reader.lock.acquire()
            try:
                blocked = self.read()
            finally:
                self.reader.lock.release()
            self.assertEqual(blocked['status'], 'unavailable')
            self.assertEqual(blocked['recently_merged'], [])
            self.publish()
            self.assertEqual(self.read()['recently_merged'], [], 'Re-exporting unchanged old source cannot renew history')
        self.assertEqual(good['recently_merged'], self.blob['recently_merged'], 'Expiry does not mutate prior responses')

    def test_recently_merged_and_active_share_row_and_file_budgets(self):
        self.blob['recently_merged'] = [recent_row(self.blob, number) for number in range(100, 199)]
        self.publish()
        self.assertEqual(len(self.read()['recently_merged']), 99)
        self.blob['recently_merged'].append(recent_row(self.blob, 199))
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'])
        self.publish()
        self.assertEqual(self.read()['status'], 'unavailable')
        self.blob['items'] = []
        self.publish()
        self.assertEqual(len(self.read()['recently_merged']), 100)
        self.blob['unused'] = 'x' * connector.MAX_SNAPSHOT
        self.publish()
        self.assertEqual(self.read()['status'], 'unavailable')

    def test_recently_merged_never_counts_alerts_decorates_or_accepts_actions(self):
        self.blob['change_tracking'] = {'generation':'c' * 32, 'version':2}
        self.blob['items'][0].update(attention_fields=[], field_versions={'ci':2})
        self.blob['recently_merged'] = [recent_row(self.blob)]
        self.publish()
        handler = self.handler()
        agent = {'id':'a' * 64, 'session':'fixture', 'project':'/work/example',
                 'server':'fixture', 'pane':'p1', 'terminal':'t1', 'cli':'claude'}
        endpoint = '/api/project-prs?thread=' + agent['id']
        request_id = '00000000-0000-4000-8000-000000000022'
        with patch.object(server, 'discover', return_value=[agent]):
            result = self.request(handler, endpoint)[1]
            self.assertFalse(result['update_unseen'])
            self.assertEqual(result['recently_merged'], self.blob['recently_merged'])
            listing = self.request(handler, '/api/threads')[1]
            self.assertEqual(listing['project_pr_counts'], {'/work/example':1})
            self.assertFalse(listing['project_pr_updates']['/work/example']['unseen'])
            marker = {**self.blob['change_tracking'], 'snapshot_id':result['snapshot_id'],
                      'number':41, 'action':'show-comments'}
            self.assertIsNone(connector.action_snapshot(result, marker))
            self.assertFalse(server.pr_action_matches(result, marker))
            payload = {'thread':agent['id'], 'request_id':request_id,
                       'text':'Synthetic history action must not forward', 'pr_action':marker}
            with patch.object(server.SubmissionJournal, 'send') as send:
                self.assertEqual(self.post(handler, '/api/send', payload)[0], 409)
                send.assert_not_called()
            journal = server.SubmissionJournal(self.root / 'state')
            with journal.connect() as db:
                db.execute('INSERT INTO requests (request_id,thread,payload,state,session_key,forwarded_at,created_at) '
                           'VALUES (?,?,?,?,?,?,?)', (request_id, agent['id'], json.dumps(payload), 'accepted',
                                                      'fixture', server.time.time(), server.time.time()))
            acknowledgment = {'thread':agent['id'], 'request_id':request_id, **marker}
            self.assertEqual(self.post(handler, '/api/project-prs/action', acknowledgment)[0], 409)
            views = server.connector_views.Store(journal)
            with self.assertRaises(ValueError):
                views.acknowledge_action(result, marker['generation'], marker['version'], marker['snapshot_id'], 41)
            self.blob['items'] = []
            self.blob['change_tracking']['version'] = 3
            self.publish()
            result = self.request(handler, endpoint)[1]
            self.assertFalse(result['update_unseen'], 'A history-only producer update cannot create attention')
            self.assertEqual(result['recently_merged'], self.blob['recently_merged'])
            self.assertEqual(self.request(handler, '/api/threads')[1]['project_pr_counts'], {'/work/example':0})
            self.assertFalse(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])

    def test_snapshot_identity_changes_on_reexport_without_freshening_source(self):
        initial = self.read()
        self.assertRegex(initial['snapshot_id'], r'^[a-f0-9]{64}$')
        self.assertEqual(self.read()['snapshot_id'], initial['snapshot_id'])
        self.publish()  # Atomic replacement of identical cached data.
        next_export = self.read()
        self.assertNotEqual(next_export['snapshot_id'], initial['snapshot_id'])
        self.assertEqual(next_export['updated_at'], initial['updated_at'])
        self.assertEqual(next_export['items'], initial['items'])
        self.path.unlink()
        self.assertEqual(self.read()['snapshot_id'], next_export['snapshot_id'])

    def test_dashboard_column_labels_are_optional_and_producer_owned(self):
        row = self.read()['items'][0]
        self.assertEqual([row[name] for name in ('my_review', 'created', 'updated')], ['-', '-', '-'])
        labels = {'my_review': 'RE-REVIEW R2', 'created': '12-01', 'updated': '12-18'}
        self.blob['items'][0].update(labels)
        self.publish()
        row = self.read()['items'][0]
        self.assertEqual({key: row[key] for key in labels}, labels)
        for key, value in [('my_review', 'x' * 101), ('created', 'x' * 81), ('updated', [])]:
            bad = copy.deepcopy(self.blob)
            bad['items'][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, self.blob['repository'])

    def test_review_tooltip_is_optional_bounded_plain_text_without_changing_verdict(self):
        self.assertNotIn('review_tooltip', self.read()['items'][0])
        row = self.blob['items'][0]
        row['review_tooltip'] = '0 approvals out of 1 tracked human reviewer. Changes requested: reviewer-one.'
        row['review'] = 'changes 0/1'
        source_stamp = self.blob['updated_at']
        self.publish()
        result = self.read()
        self.assertEqual(result['items'][0]['review_tooltip'], row['review_tooltip'])
        self.assertEqual(result['items'][0]['review'], 'changes 0/1')
        self.assertEqual(result['updated_at'], source_stamp)
        self.path.unlink()
        cached = self.read()
        self.assertEqual(cached['status'], 'unavailable')
        self.assertEqual(cached['items'][0]['review_tooltip'], row['review_tooltip'], 'Last-good details retain their original snapshot provenance')
        self.assertEqual(cached['updated_at'], source_stamp)
        row['review_tooltip'] = 'Reviewers:\n  <img src=x onerror=alert(1)>\x00\x1b\t Plain text'
        self.publish()
        self.assertEqual(self.read()['items'][0]['review_tooltip'], 'Reviewers: <img src=x onerror=alert(1)> Plain text')
        for invalid in (None, True, [], {}, 'x' * 2001):
            bad = copy.deepcopy(self.blob)
            bad['items'][0]['review_tooltip'] = invalid
            with self.subTest(value=str(invalid)[:40]), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        row['review_tooltip'] = 'x' * 2000
        self.publish()
        self.assertEqual(len(self.read()['items'][0]['review_tooltip']), 2000)

    def test_my_review_tooltip_is_optional_bounded_plain_text_and_passive(self):
        self.assertNotIn('my_review_tooltip', self.read()['items'][0])
        row = self.blob['items'][0]
        row.update(my_review='RE-REVIEW R3', my_review_tooltip='Round 3: direct review request pending. Two rounds completed. Last verdict: COMMENTED. Replies are not proof of fixes.')
        source_stamp = self.blob['updated_at']
        self.publish()
        result = self.read()
        self.assertEqual(result['items'][0]['my_review_tooltip'], row['my_review_tooltip'])
        self.assertEqual(result['items'][0]['my_review'], 'RE-REVIEW R3')
        self.assertEqual(result['updated_at'], source_stamp)
        self.path.unlink()
        cached = self.read()
        self.assertEqual(cached['status'], 'unavailable')
        self.assertEqual(cached['items'][0]['my_review_tooltip'], row['my_review_tooltip'])
        row['my_review_tooltip'] = 'Detail:\n <img src=x onerror=alert(1)>\x00\x1b\t text'
        self.publish()
        self.assertEqual(self.read()['items'][0]['my_review_tooltip'], 'Detail: <img src=x onerror=alert(1)> text')
        for invalid in (None, True, [], {}, 'x' * 2001):
            bad = copy.deepcopy(self.blob)
            bad['items'][0]['my_review_tooltip'] = invalid
            with self.subTest(value=str(invalid)[:40]), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        row['my_review_tooltip'] = 'x' * 2000
        self.publish()
        self.assertEqual(len(self.read()['items'][0]['my_review_tooltip']), 2000)

    def test_approval_presentation_is_optional_head_bound_and_passive(self):
        self.assertNotIn('approval_presentation', self.read()['items'][0])
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, review='Approved')
        for head in ('a' * 40, 'b' * 64):
            row['head_sha'] = head
            for state in ('clean', 'followups'):
                value = {'head_sha': head, 'review_decision': 'APPROVED', 'state': state,
                         'summary': 'Optional detail: <img src=x> literal text.'}
                row['approval_presentation'] = value
                original = copy.deepcopy(self.blob)
                with patch.object(server.subprocess, 'run', side_effect=AssertionError('No forge or Git')):
                    result = connector.validate_snapshot(self.blob, self.blob['repository'])
                self.assertEqual(result['items'][0]['approval_presentation'], value)
                self.assertIsNot(result['items'][0]['approval_presentation'], value)
                self.assertEqual(self.blob, original)
                for field in ('review', 'my_review', 'ci', 'attention_fields', 'review_resolution', 'merge_status'):
                    self.assertEqual(result['items'][0].get(field), connector.validate_snapshot(
                        dict(self.blob, items=[{k: v for k, v in row.items() if k != 'approval_presentation'}]),
                        self.blob['repository'])['items'][0].get(field))
        row['approval_presentation']['summary'] = 'Detail:\n <img src=x>\x00\x1b\t text'
        self.publish()
        self.assertEqual(self.read()['items'][0]['approval_presentation']['summary'], 'Detail: <img src=x> text')
        self.path.unlink()
        self.assertEqual(self.read()['status'], 'unavailable')
        self.assertIn('approval_presentation', self.read()['items'][0], 'Fallback retains original provenance, not fresh evidence')

    def test_approval_presentation_rejects_malformed_or_unbound_evidence(self):
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, review='Approved', approval_presentation={
            'head_sha': 'a' * 40, 'review_decision': 'APPROVED', 'state': 'clean', 'summary': 'No follow-ups.'})
        for key, value in [('head_sha', 'b' * 40), ('review_decision', 'approved'),
                           ('review_decision', 'CHANGES_REQUESTED'), ('state', 'unknown'), ('state', True),
                           ('summary', ''), ('summary', ' \t'), ('summary', None), ('summary', []),
                           ('summary', 'x' * 1001), ('extra', True)]:
            bad = copy.deepcopy(self.blob)
            bad['items'][0]['approval_presentation'][key] = value
            with self.subTest(key=key, value=str(value)[:30]), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for value in (None, [], True, {}, {'state': 'clean'}):
            bad = copy.deepcopy(self.blob); bad['items'][0]['approval_presentation'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for state in ('DRAFT', 'CLOSED', 'MERGED', 'UNKNOWN'):
            bad = copy.deepcopy(self.blob); bad['items'][0]['state'] = state
            with self.subTest(state=state), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        bad = copy.deepcopy(self.blob); del bad['items'][0]['head_sha']
        with self.assertRaises(ValueError):
            connector.validate_snapshot(bad, bad['repository'])
        row['approval_presentation']['summary'] = 'x' * 1000
        self.assertEqual(len(connector.validate_snapshot(self.blob, self.blob['repository'])['items'][0]['approval_presentation']['summary']), 1000)

    def test_merge_status_is_optional_exact_and_producer_owned_without_side_effects(self):
        self.assertNotIn('merge_status', self.read()['items'][0])
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, base='Display label', viewer_is_author=False)
        source_stamp = self.blob['updated_at']
        for head_length, base_length in ((40, 40), (64, 64), (40, 64), (64, 40)):
            row['head_sha'] = 'a' * head_length
            for state in ('CONFLICTING', 'CLEAN', 'BEHIND', 'UNKNOWN'):
                for can_update in (True, False, None):
                    row['merge_status'] = {'state':state, 'head_sha':row['head_sha'],
                                           'base_sha':'b' * base_length, 'base_ref':'release/topic-1',
                                           'can_update':can_update}
                    original = copy.deepcopy(self.blob)
                    with self.subTest(head=head_length, base=base_length, state=state, can_update=can_update), \
                            patch.object(server.subprocess, 'run', side_effect=AssertionError('No repository operations')):
                        result = connector.validate_snapshot(self.blob, self.blob['repository'])
                    self.assertEqual(result['items'][0]['merge_status'], row['merge_status'])
                    self.assertIsNot(result['items'][0]['merge_status'], row['merge_status'])
                    self.assertEqual(self.blob, original)
        self.publish()
        before = self.path.read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No discovery or Git')):
            result = self.read()
        self.assertEqual(result['items'][0]['merge_status'], row['merge_status'])
        self.assertEqual(result['items'][0]['base'], 'Display label')
        self.assertEqual(result['items'][0]['review'], 'pending 0/1')
        self.assertEqual(result['updated_at'], source_stamp)
        self.assertEqual(self.path.read_bytes(), before)
        del row['merge_status']
        self.publish()
        self.assertNotIn('merge_status', self.read()['items'][0], 'Do not infer mergeability from PR labels')

    def test_merge_status_rejects_malformed_metadata_and_mismatched_head(self):
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, merge_status={
            'state':'CONFLICTING', 'head_sha':'a' * 40, 'base_sha':'b' * 40,
            'base_ref':'main', 'can_update':True})
        original = copy.deepcopy(self.blob)
        invalid = []
        for value in (None, True, [], '', 'CONFLICTING', 1, {}):
            bad = copy.deepcopy(original)
            bad['items'][0]['merge_status'] = value
            invalid.append(bad)
        for key in row['merge_status']:
            bad = copy.deepcopy(original)
            del bad['items'][0]['merge_status'][key]
            invalid.append(bad)
        for key, values in (
                ('state', ('conflicting', 'OPEN', '', None, True, [], {})),
                ('head_sha', ('b' * 40, 'A' * 40, 'a' * 39, 'a' * 41, 'a' * 64, None, True, [], {})),
                ('base_sha', ('B' * 40, 'g' * 40, 'b' * 39, 'b' * 41, 'b' * 63, 'b' * 65,
                              'b' * 40 + '\n', '', None, True, [], {})),
                ('can_update', (0, 1, 'true', 'false', [], {})),
                ('extra', ('not forwarded',))):
            for value in values:
                bad = copy.deepcopy(original)
                bad['items'][0]['merge_status'][key] = value
                invalid.append(bad)
        for state in ('DRAFT', 'MERGED', 'CLOSED', 'UNKNOWN'):
            bad = copy.deepcopy(original)
            bad['items'][0]['state'] = state
            invalid.append(bad)
        bad = copy.deepcopy(original)
        del bad['items'][0]['head_sha']
        invalid.append(bad)
        for head in ('a' * 39, 'A' * 40, 'a' * 40 + '\n', None, False, []):
            bad = copy.deepcopy(original)
            bad['items'][0]['head_sha'] = head
            bad['items'][0]['merge_status']['head_sha'] = head
            invalid.append(bad)
        for bad in invalid:
            with self.subTest(row=bad['items'][0]), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        self.assertEqual(self.blob, original)
        self.publish()
        valid = self.read()
        row['merge_status']['head_sha'] = 'b' * 40
        self.publish()
        result = self.read()
        self.assertEqual(result['status'], 'unavailable')
        self.assertTrue(result['stale'])
        self.assertEqual(result['items'], valid['items'])
        self.assertEqual(result['snapshot_id'], valid['snapshot_id'])

    def test_merge_status_base_ref_uses_bounded_literal_safe_git_refs(self):
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, merge_status={
            'state':'BEHIND', 'head_sha':'a' * 40, 'base_sha':'b' * 40,
            'base_ref':'main', 'can_update':None})
        for ref in ('main', 'release/2.0', 'refs/heads/main', 'topic_1+test', 'UPPER', 'a' * 200):
            row['merge_status']['base_ref'] = ref
            with self.subTest(ref=ref):
                result = connector.validate_snapshot(self.blob, self.blob['repository'])
                self.assertEqual(result['items'][0]['merge_status']['base_ref'], ref)
        invalid = [None, True, 1, [], {}, '', 'a' * 201, '@', '-main', '/main', 'main/',
                   'main//topic', 'main..topic', 'main@{1}', 'main.', '.main', 'main/.topic',
                   'main.lock', 'main.lock/topic', 'main/topic.lock', 'main\\topic',
                   *['main' + char + 'topic' for char in '~^:?*['],
                   *['main' + chr(code) + 'topic' for code in range(33)],
                   *['main' + chr(code) + 'topic' for code in range(127, 160)],
                   'ma' + chr(233) + 'n']
        for ref in invalid:
            row['merge_status']['base_ref'] = ref
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                connector.validate_snapshot(self.blob, self.blob['repository'])

    def test_merge_field_versions_are_producer_owned_and_strict(self):
        self.blob['change_tracking'] = {'generation':'a' * 32, 'version':7}
        self.blob['items'][0]['field_versions'] = {'merge':7}
        result = connector.validate_snapshot(self.blob, self.blob['repository'])
        self.assertEqual(result['items'][0]['field_versions'], {'merge':7})
        for version in (True, None, 0, -1, 8, 7.0, '7', [], {}):
            self.blob['items'][0]['field_versions']['merge'] = version
            with self.subTest(version=version), self.assertRaises(ValueError):
                connector.validate_snapshot(self.blob, self.blob['repository'])

    def test_resolution_metadata_is_strict_current_head_and_producer_owned(self):
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, viewer_is_author=True, review_resolution={
            'head_sha':'a' * 40, 'review_decision':'APPROVED', 'complete':True,
            'unresolved':4, 'outdated':3, 'can_resolve':True, 'required':True})
        self.publish()
        before = self.path.read_bytes()
        result = self.read()['items'][0]
        self.assertEqual(result['review_resolution'], row['review_resolution'])
        self.assertEqual(result['review'], 'pending 0/1', 'Never calculate labels from resolution hints')
        self.assertEqual(before, self.path.read_bytes())
        for key, value in [('head_sha','b'*40), ('review_decision','approved'), ('complete',1),
                           ('unresolved',True), ('unresolved',-1), ('unresolved',10001),
                           ('outdated',5), ('outdated',1.5), ('can_resolve','true'),
                           ('required',0), ('command','resolve everything')]:
            bad = copy.deepcopy(self.blob); bad['items'][0]['review_resolution'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for changes in ({'complete':False}, {'unresolved':0,'outdated':0}, {'review_decision':'REVIEW_REQUIRED'}):
            bad=copy.deepcopy(self.blob);bad['items'][0]['review_resolution'].update(changes)
            with self.assertRaises(ValueError): connector.validate_snapshot(bad,bad['repository'])
        for field,value in [('viewer_is_author',False),('state','MERGED'),('head_sha','b'*40)]:
            bad=copy.deepcopy(self.blob);bad['items'][0][field]=value
            with self.assertRaises(ValueError): connector.validate_snapshot(bad,bad['repository'])
        for required in (True,False,None):
            row['review_resolution'].update(required=required,can_resolve=False,complete=False)
            self.publish()
            self.assertIs(self.read()['items'][0]['review_resolution']['required'],required)
        del row['review_resolution'];self.publish()
        self.assertNotIn('review_resolution',self.read()['items'][0])

    def test_resolve_action_metadata_uses_existing_receipt_contract(self):
        action={'generation':'a'*32,'version':1,'snapshot_id':'b'*64,'number':42,'action':'resolve-comments'}
        self.assertEqual(server.validate_pr_action(action),action)
        for name in ('resolve','resolve_comments','resolve-comments --all','resolve-comments '):
            with self.assertRaises(ValueError): server.validate_pr_action({**action,'action':name})

    def test_resolve_conflicts_action_metadata_is_exact_and_shared_with_native(self):
        import re
        expected = {'review', 'rereview', 'approve', 'post', 'show-comments',
                    'address-comments', 'commit-push', 'request-rereview', 'resolve-comments', 'resolve-conflicts', 'merge'}
        self.assertEqual(server.PR_ACTIONS, expected)
        action = {'generation':'a' * 32, 'version':1, 'snapshot_id':'b' * 64,
                  'number':42, 'action':'resolve-conflicts'}
        self.assertEqual(server.validate_pr_action(action), action)
        for name in ('resolve_conflicts', 'Resolve-conflicts', 'resolve-conflicts ',
                     'resolve-conflicts --all', 'resolve-conflicts\n', 'merge --admin', 'Merge', '', None, True, [], {}):
            with self.subTest(name=name), self.assertRaises(ValueError):
                server.validate_pr_action({**action, 'action':name})
        for key in ('path', 'base_sha', 'head_sha', 'base_ref', 'command'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                server.validate_pr_action({**action, key:'not an operation grant'})
        native = (ROOT / 'src-tauri/src/main.rs').read_text()
        block = native[native.index('fn valid_pr_action_fields('):native.index('fn valid_prompt_pr_action(')]
        names = re.search(r'Some\(("review".*?)\)\)', block)[1]
        self.assertEqual(set(re.findall(r'"([a-z-]+)"', names)), expected)
        self.assertIn('fn resolve_conflicts_uses_the_same_prompt_and_receipt_metadata_guards()', native)
        # Source parity only; running the native Rust tests still requires Cargo.

    def test_awaiting_rereview_is_explicit_current_head_metadata(self):
        row = self.blob['items'][0]
        self.assertNotIn('review_followup', self.read()['items'][0])
        row.update(head_sha='a' * 40, review='changes 0/1', review_followup={
            'state':'AWAITING_REREVIEW', 'head_sha':'a' * 40,
            'requested_at':self.blob['updated_at'], 'reviewers':['reviewer-one']})
        self.publish()
        result = self.read()['items'][0]
        self.assertEqual(result['review'], 'changes 0/1')
        self.assertEqual(result['review_followup'], row['review_followup'])
        for field, value in [('head_sha','b'*40), ('state','ADDRESSED'), ('requested_at','2099-01-01T00:00:00Z'),
                             ('reviewers',[]), ('reviewers',['person','PERSON']), ('reviewers',['<script>'])]:
            bad = copy.deepcopy(self.blob); bad['items'][0]['review_followup'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        for state in ('DRAFT','MERGED','CLOSED','UNKNOWN'):
            bad = copy.deepcopy(self.blob); bad['items'][0]['state'] = state
            with self.subTest(state=state), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, bad['repository'])
        bad = copy.deepcopy(self.blob); del bad['items'][0]['head_sha']
        with self.assertRaises(ValueError):
            connector.validate_snapshot(bad, bad['repository'])
        # Local action markers and an author claim are not lifecycle evidence.
        plain = copy.deepcopy(self.blob); plain['items'][0].pop('review_followup'); plain['items'][0]['addressed_comments'] = True
        self.assertNotIn('review_followup', connector.validate_snapshot(plain, plain['repository'])['items'][0])

    def test_viewer_ownership_is_explicit_optional_and_strict(self):
        self.assertNotIn('viewer_is_author', self.read()['items'][0])
        for own in (True, False):
            self.blob['items'][0]['viewer_is_author'] = own
            self.publish()
            self.assertIs(self.read()['items'][0]['viewer_is_author'], own)
        for invalid in (None, 0, 1, 'true', 'false', [], {}):
            bad = copy.deepcopy(self.blob)
            bad['items'][0]['viewer_is_author'] = invalid
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                connector.validate_snapshot(bad, self.blob['repository'])
        self.blob['items'][0].pop('viewer_is_author')
        self.blob['items'][0].update(author='viewer', my_review='-')
        self.publish()
        self.assertNotIn('viewer_is_author', self.read()['items'][0], 'Never infer ownership from display labels')

    def test_generic_title_links_are_optional_bounded_and_plain(self):
        self.assertEqual(self.read()['items'][0]['title_links'], [])
        row = self.blob['items'][0]
        row['title'] = 'Fix TASK-42 and BUG-7; TASK-42'
        row['title_links'] = [{'text': 'TASK-42', 'url': 'https://issues.example/browse/TASK-42', 'ignored': 'not forwarded'},
                              {'text': 'BUG-7', 'url': 'https://tracker.example/issue/7?view=full#details'}]
        self.publish()
        links = self.read()['items'][0]['title_links']
        self.assertEqual(links, [{key: item[key] for key in ('text', 'url')} for item in row['title_links']])
        original = copy.deepcopy(self.blob)
        for invalid in (None, {}, [1], [{'text': '', 'url': links[0]['url']}],
                        [{'text': 'missing', 'url': links[0]['url']}],
                        [{'text': 'TASK-42 ', 'url': links[0]['url']}], links * 9,
                        [links[0], links[0]], [links[0], {'text': 'TASK', 'url': links[0]['url']}]):
            blob = copy.deepcopy(original); blob['items'][0]['title_links'] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                connector.validate_snapshot(blob, blob['repository'])

    def test_title_link_urls_reject_active_or_ambiguous_destinations(self):
        urls = ['javascript:alert(1)', 'data:text/html,x', 'file:///secret', 'http://issues.example/x',
                'https://user:pass@issues.example/x', 'https://issues.example:443/x',
                'https://issues.example\\\\@other.example/x', 'https://issues.example/line\nnext',
                'https://issues.example/%0aheader', 'https://issues.example/%5cpath',
                'https://issues.example/%zz', 'https://issues.example/<script>',
                'https://bad..example/x', 'https://issues.example/' + 'x' * 2048]
        for url in urls:
            blob = copy.deepcopy(self.blob)
            blob['items'][0].update(title='TASK-42', title_links=[{'text': 'TASK-42', 'url': url}])
            with self.subTest(url=url), self.assertRaises(ValueError):
                connector.validate_snapshot(blob, blob['repository'])

    def test_sidebar_counts_use_only_delivered_mapped_project_snapshots(self):
        with patch.object(self.reader, 'read', wraps=self.reader.read) as read:
            counts = self.reader.counts(['/work/example', '/work/example/src', '/work/example', '/other'])
        self.assertEqual(counts, {'/work/example': 1, '/work/example/src': 1})
        self.assertEqual(read.call_count, 1, 'Workspace aliases sharing one mapping read only once per listing')
        self.blob['stale'] = True
        self.publish()
        self.assertEqual(self.reader.counts(['/work/example']), {'/work/example': 1})
        self.blob['items'] = []
        self.publish()
        self.assertEqual(self.reader.counts(['/work/example']), {'/work/example': 0})
        self.path.unlink()
        self.assertEqual(self.reader.counts(['/work/example']), {}, 'Unavailable data is not a false zero')
        self.assertEqual(connector.ProjectPRs().counts(['/work/example']), {})

    def test_empty_is_explicit_and_order_preserved(self):
        other = dict(self.blob['items'][0], number=41, url='https://github.com/example/project/pull/41', state='MERGED')
        self.blob['items'] = [other, self.blob['items'][0]]
        self.publish()
        self.assertEqual([r['number'] for r in self.read()['items']], [41, 42])
        self.blob['items'] = []
        self.publish()
        self.assertEqual(self.read()['status'], 'ok')
        self.assertEqual(self.read()['items'], [])

    def test_age_and_producer_staleness_are_honest(self):
        for stamp, stale in [(datetime.now(timezone.utc) - timedelta(hours=3), False),
                             (datetime.now(timezone.utc) + timedelta(minutes=2), False),
                             (datetime.now(timezone.utc), True)]:
            self.blob.update(updated_at=stamp.isoformat(), stale=stale)
            self.publish()
            self.assertEqual(self.read()['status'], 'stale')
            self.assertEqual(self.read()['updated_at'], self.blob['updated_at'])
        self.blob.update(updated_at=datetime.now(timezone(timedelta(hours=-7))).isoformat(), stale=False)
        self.publish()
        self.assertEqual(self.read()['status'], 'ok')

    def test_missing_partial_and_invalid_preserve_last_good_without_renewal(self):
        good = self.read()
        self.path.unlink()
        missing = self.read()
        self.assertEqual(missing['items'], good['items'])
        self.assertEqual(missing['status'], 'unavailable')
        self.assertTrue(missing['stale'])
        self.assertEqual(missing['updated_at'], good['updated_at'])
        self.path.write_text('{"schema_version":')
        self.path.chmod(0o600)
        self.assertEqual(self.read()['items'], good['items'])
        fresh_reader = connector.ProjectPRs(self.config)
        self.assertEqual(fresh_reader.read('/work/example')['items'], [])
        self.assertEqual(fresh_reader.read('/work/example')['status'], 'unavailable')

    def test_contract_rejects_dashboard_dump_and_wrong_types(self):
        original = copy.deepcopy(self.blob)
        invalid = [dict(schema_version=2), dict(schema_version=True), dict(repository='github.com/other/project'),
                   dict(stale='false'), dict(updated_at='2026-12-18 09:00:00 MST'),
                   dict(updated_at='2026-12-18T09:00:00'), dict(items={}), dict(truncated=1),
                   dict(items=[1]), dict(items=[original['items'][0]] * 101)]
        for changes in invalid:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    connector.validate_snapshot(original | changes, original['repository'])
        self.path.write_text(json.dumps({'panels': [], 'generated': 'now'}))
        self.assertEqual(self.read()['status'], 'unavailable')

    def test_all_pr_urls_belong_to_exact_configured_forge_repo(self):
        invalid = ['http://github.com/example/project/pull/42', 'https://other.example/example/project/pull/42',
                   'https://github.com/example/other/pull/42', 'https://u:p@github.com/example/project/pull/42',
                   'https://github.com:443/example/project/pull/42', 'https://github.com/example/project/pull/42?x=1',
                   'https://github.com/example/project/pull/42#x', 'https://github.com/example/project/pull/0',
                   'https://github.com/example/project/pull/41', 'https://github.com/example/project/pull/%34%32',
                   'https://github.com/example/project/pull/42\n', 'https://github.com/example/project/pull/42?',
                   'https://github.com\\@evil.example/example/project/pull/42', 'javascript:alert(1)']
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(ValueError):
                blob = copy.deepcopy(self.blob)
                blob['items'][0]['url'] = url
                connector.validate_snapshot(blob, self.blob['repository'])

    def test_rows_are_bounded_unique_and_unknown_is_not_pass(self):
        for changes in [{'number': True}, {'state': 'PASS'}, {'title': 'x' * 501}, {'ci': []}, {'p0': 1}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                blob = copy.deepcopy(self.blob)
                blob['items'][0].update(changes)
                connector.validate_snapshot(blob, self.blob['repository'])
        self.blob['items'].append(copy.deepcopy(self.blob['items'][0]))
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'])
        self.blob['items'].pop()
        self.blob['items'][0].update(state='UNKNOWN', ci='?', review='?')
        result = connector.validate_snapshot(self.blob, self.blob['repository'])
        self.assertEqual(result['items'][0]['ci'], '?')

    def test_snapshot_permissions_symlink_fifo_and_size_fail_closed(self):
        for mode in (0o644, 0o640, 0o666):
            self.path.chmod(mode)
            self.assertEqual(self.read()['status'], 'unavailable')
        self.path.unlink()
        target = self.root / 'other.json'
        target.write_text(json.dumps(self.blob)); target.chmod(0o600)
        self.path.symlink_to(target)
        self.assertEqual(self.read()['status'], 'unavailable')
        self.path.unlink(); os.mkfifo(self.path, mode=0o600)
        self.assertEqual(self.read()['status'], 'unavailable')
        self.path.unlink(); self.path.write_bytes(b' ' * (connector.MAX_SNAPSHOT + 1)); self.path.chmod(0o600)
        self.assertEqual(self.read()['status'], 'unavailable')

    def test_private_directories_and_child_symlinks(self):
        self.project.chmod(0o755)
        self.assertEqual(self.read()['status'], 'unavailable')
        self.project.chmod(0o700)
        moved = self.inbox / 'moved'
        self.project.rename(moved)
        self.project.symlink_to(moved, target_is_directory=True)
        self.assertEqual(self.read()['status'], 'unavailable')
        self.project.unlink(); moved.rename(self.project)
        self.inbox.chmod(0o755)
        self.assertEqual(self.read()['status'], 'unavailable')
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)

    def test_duplicate_json_and_invalid_config_fail_closed(self):
        self.config.write_text('{"inbox":"one","inbox":"two","projects":[]}')
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)
        self.write_config(); self.config.chmod(0o644)
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)
        self.config.chmod(0o600)
        for change in [{'inbox': 'relative'}, {'snapshot': str(self.path)}, {'projects': []},
                       {'projects': [{'root': '/', 'key': 'x', 'repository': 'github.com/example/project'}]},
                       {'projects': [{'root': '/work/example', 'key': '../escape', 'repository': 'github.com/example/project'}]}]:
            self.write_config()
            self.config.write_text(json.dumps(self.settings | change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                connector.ProjectPRs(self.config)

    def test_longest_root_boundary_mapping_without_git_or_tree_walk(self):
        self.settings['projects'].append({'root': '/work/example/sub', 'key': 'sub', 'repository': 'forge.example/org/sub'})
        self.write_config(); reader = connector.ProjectPRs(self.config)
        self.assertEqual(reader.project_mapping('/work/example/sub/deep'), ('sub', 'forge.example/org/sub'))
        self.assertEqual(reader.project_mapping('/work/example/submarine'), ('example', 'github.com/example/project'))
        self.assertIsNone(reader.project_mapping('/work/example-other'))

    def test_different_repo_cannot_reuse_same_inbox_key(self):
        self.settings['projects'].append({'root': '/work/other', 'key': 'example', 'repository': 'github.com/other/project'})
        self.write_config()
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)

    def handler(self, configured=True):
        captured = {}
        class FakeServer:
            server_port = 4317
            def __init__(self, address, handler):
                captured['handler'] = handler
            def serve_forever(self):
                pass
            def server_close(self):
                pass
        no_shells = type('NoShellIndex', (), {'decorate': lambda self, agents: agents, 'close': lambda self: None})()
        with (patch.object(server, 'PrivateHTTPServer', FakeServer),
              patch.object(server, 'claude_integration_installed', return_value=True),
              patch.object(server, 'BackgroundShellIndex', return_value=no_shells),
              patch.object(server, 'LoopStatusIndex', return_value=no_shells),
              patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43),
              patch('sys.stdout', io.StringIO())):
            server.serve(4317, set(), discover_all=True, state_dir=self.root / 'state', connectors_config=str(self.config) if configured else None)
        return captured['handler']

    def request(self, handler, path, authorized=True, host='localhost:4317'):
        request = object.__new__(handler)
        request.path = path
        request.headers = Message()
        request.headers['Host'] = host
        if authorized:
            request.headers['Authorization'] = 'Bearer ' + 'f' * 43
        replies = []
        request.reply = lambda status, body, *args: replies.append((status, body))
        request.do_GET()
        return replies[0]

    def test_handler_auth_exact_query_live_scope_and_capability(self):
        handler = self.handler()
        agent = {'id': 'a' * 64, 'session': 'fixture', 'project': '/work/example',
                 'server': 'fixture', 'pane': 'p1', 'terminal': 't1', 'cli': 'claude'}
        endpoint = '/api/project-prs?thread=' + agent['id']
        with patch.object(server, 'discover', return_value=[agent]), patch.object(server.subprocess, 'run', side_effect=AssertionError('No collector')):
            self.assertEqual(self.request(handler, endpoint, authorized=False)[0], 401)
            self.assertEqual(self.request(handler, endpoint, host='foreign.example')[0], 403)
            listing = self.request(handler, '/api/threads')[1]
            self.assertEqual(listing['project_prs_enabled'], True)
            self.assertEqual(listing['project_pr_counts'], {'/work/example': 1})
            status_code, data = self.request(handler, endpoint)
            self.assertEqual(status_code, 200); self.assertEqual(data['items'][0]['number'], 42)
            project = agent['project']
            revisions = listing['project_pr_revisions']
            self.assertEqual(revisions, {project: [[data['snapshot_id'], 'ok']]})
            self.assertEqual(self.request(handler, '/api/threads')[1]['project_pr_revisions'], revisions)
            self.publish()  # Replacement invalidates action pins even without semantic changes.
            replacement = self.request(handler, '/api/threads')[1]['project_pr_revisions']
            self.assertNotEqual(replacement, revisions)
            with patch.object(connector, 'datetime', wraps=datetime) as clock:
                clock.now.return_value = datetime.now(timezone.utc) + timedelta(hours=3)
                expired = self.request(handler, '/api/threads')[1]['project_pr_revisions']
            self.assertEqual(expired, {project: [[replacement[project][0][0], 'stale']]})
            for query in ('', '?thread=../secret', '?thread=' + agent['id'] + '&path=secret', '?thread=' + agent['id'] + '&thread=' + agent['id']):
                self.assertEqual(self.request(handler, '/api/project-prs' + query)[0], 400)
            self.assertEqual(self.request(handler, '/api/project-prs?thread=' + 'b' * 64)[0], 404)
            self.assertNotIn(str(self.inbox), json.dumps(data))
        with patch.object(server, 'discover', side_effect=[[agent], []]):
            self.assertEqual(self.request(handler, endpoint)[0], 404)
        disabled = self.handler(configured=False)
        with patch.object(server, 'discover', return_value=[agent]):
            self.assertFalse(self.request(disabled, '/api/threads')[1]['project_prs_enabled'])
            self.assertEqual(self.request(disabled, endpoint)[1]['status'], 'disabled')

    def post(self, handler, path, payload, authorized=True, headers=None):
        request=object.__new__(handler);request.path=path;request.headers=Message()
        request.headers['Host']='localhost:4317';request.headers['Content-Type']='application/json'
        if authorized:request.headers['Authorization']='Bearer '+'f'*43
        body=json.dumps(payload).encode();request.headers['Content-Length']=str(len(body))
        for key,value in (headers or {}).items():request.headers[key]=value
        request.rfile=io.BytesIO(body);request.connection=type('Connection',(),{'settimeout':lambda self,value:None})()
        replies=[];request.reply=lambda status,body,*args:replies.append((status,body));request.do_POST()
        return replies[0]

    def test_attention_reaches_snapshot_and_sidebar_without_acknowledgment(self):
        self.blob['change_tracking'] = {'generation': 'c' * 32, 'version': 2}
        self.blob['items'][0].update(field_versions={'review': 2, 'ci': 2}, attention_fields=[])
        self.publish()
        handler = self.handler()
        agent = {'id': 'a' * 64, 'session': 'fixture', 'project': '/work/example',
                 'server': 'fixture', 'pane': 'p1', 'terminal': 't1', 'cli': 'claude'}
        with patch.object(server, 'discover', return_value=[agent]), patch.object(server.subprocess, 'run', side_effect=AssertionError('No collector')):
            data = self.request(handler, '/api/project-prs?thread=' + agent['id'])[1]
            self.assertFalse(data['update_unseen'])
            self.assertEqual(data['items'][0]['attention_fields'], [])
            self.assertEqual(data['items'][0]['updated_fields'], ['review', 'ci'])
            self.assertEqual(data['items'][0]['handled_version'], 0)
            self.assertFalse(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])
            self.blob['change_tracking']['version'] = 3
            self.blob['items'][0].update(field_versions={'review': 3, 'ci': 2}, attention_fields=['review'])
            self.publish()
            data = self.request(handler, '/api/project-prs?thread=' + agent['id'])[1]
            self.assertTrue(data['update_unseen'])
            self.assertEqual(data['items'][0]['attention_fields'], ['review'])
            self.assertEqual(data['items'][0]['handled_version'], 0)
            self.assertTrue(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])

    def test_resolve_conflicts_uses_authorized_matching_receipt_and_merge_unread_summary(self):
        self.blob['change_tracking'] = {'generation':'c' * 32, 'version':2}
        row = self.blob['items'][0]
        row.update(head_sha='a' * 40, field_versions={'merge':2}, attention_fields=['merge'],
                   merge_status={'state':'CONFLICTING', 'head_sha':'a' * 40, 'base_sha':'b' * 40,
                                 'base_ref':'main', 'can_update':True})
        self.publish()
        handler = self.handler()
        agent = {'id':'a' * 64, 'session':'fixture', 'project':'/work/example',
                 'server':'fixture', 'pane':'p1', 'terminal':'t1', 'cli':'claude'}
        request_id = '00000000-0000-4000-8000-000000000003'
        endpoint = '/api/project-prs?thread=' + agent['id']
        with patch.object(server, 'discover', return_value=[agent]), \
                patch.object(server.subprocess, 'run', side_effect=AssertionError('No repository operations')):
            first = self.request(handler, endpoint)[1]
            self.assertEqual(first['items'][0]['merge_status'], row['merge_status'])
            self.assertEqual(first['items'][0]['updated_fields'], ['merge'])
            self.assertTrue(first['update_unseen'])
            self.assertTrue(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])
            marker = {**self.blob['change_tracking'], 'snapshot_id':first['snapshot_id'],
                      'number':42, 'action':'resolve-conflicts'}
            prompt = {'thread':agent['id'], 'request_id':request_id,
                      'text':'Synthetic ordinary conflict-resolution request', 'pr_action':marker}
            acknowledgment = {'thread':agent['id'], 'request_id':request_id, **marker}
            original = self.path.read_bytes()
            with patch.object(server.SubmissionJournal, 'send', return_value={
                    'thread':agent['id'], 'request_id':request_id, 'state':'accepted'}) as send:
                self.assertEqual(self.post(handler, '/api/send', prompt, authorized=False)[0], 401)
                self.assertEqual(self.post(handler, '/api/send', prompt,
                                           headers={'Origin':'https://foreign.example'})[0], 403)
                self.assertEqual(self.post(handler, '/api/send', dict(prompt, thread='f' * 64))[0], 409)
                send.assert_not_called()
                self.assertEqual(self.post(handler, '/api/send', prompt)[0], 200)
                self.assertEqual(send.call_args.args[0], prompt, 'Original prompt only; no repo-operation channel')
                before = send.call_count
                self.assertEqual(self.post(handler, '/api/send', dict(prompt, pr_action={**marker, 'snapshot_id':'e' * 64}))[0], 409)
                self.assertEqual(send.call_count, before)
            self.assertEqual(self.post(handler, '/api/project-prs/action', acknowledgment)[0], 409)
            self.assertEqual(self.post(handler, '/api/project-prs/action', acknowledgment, authorized=False)[0], 401)
            journal = server.SubmissionJournal(self.root / 'state')
            with journal.connect() as db:
                db.execute('INSERT INTO requests (request_id,thread,payload,state,session_key,forwarded_at) '
                           'VALUES (?,?,?,?,?,?)', (request_id, agent['id'], json.dumps(prompt),
                                                  'accepted', 'fixture', server.time.time()))
            for changes in ({'action':'resolve-comments'}, {'number':43}, {'version':1}):
                self.assertEqual(self.post(handler, '/api/project-prs/action', {**acknowledgment, **changes})[0], 409)
            for state, forwarded, session, thread in (
                    ('unknown', 1, 'fixture', agent['id']), ('rejected', 1, 'fixture', agent['id']),
                    ('accepted', 0, 'fixture', agent['id']), ('accepted', 1, 'other-session', agent['id']),
                    ('accepted', 1, 'fixture', 'f' * 64)):
                with journal.connect() as db:
                    db.execute('UPDATE requests SET state=?,forwarded_at=?,session_key=?,thread=?',
                               (state, forwarded, session, thread))
                self.assertEqual(self.post(handler, '/api/project-prs/action', acknowledgment)[0], 409)
            with journal.connect() as db:
                db.execute('UPDATE requests SET state=?,forwarded_at=?,session_key=?,thread=?,created_at=?',
                           ('accepted', server.time.time(), 'fixture', agent['id'], server.time.time()))
            code, result = self.post(handler, '/api/project-prs/action', acknowledgment)
            self.assertEqual(code, 200)
            self.assertEqual(result['handled_version'], 2)
            self.assertEqual(self.path.read_bytes(), original)
            self.assertFalse(self.request(handler, endpoint)[1]['update_unseen'])
            self.assertFalse(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])
            row['merge_status']['state'] = 'CLEAN'
            self.publish()
            self.assertFalse(self.request(handler, endpoint)[1]['update_unseen'], 'Never diff producer values')
            self.blob['change_tracking']['version'] = 3
            row['field_versions']['merge'] = 3
            self.publish()
            self.assertEqual(self.post(handler, '/api/project-prs/action', acknowledgment)[0], 409)
            current = self.request(handler, endpoint)[1]
            self.assertTrue(current['update_unseen'])
            self.assertEqual(current['items'][0]['updated_fields'], ['merge'])
            self.assertTrue(self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])

    def test_action_ack_requires_exact_accepted_receipt_and_preserves_producer(self):
        import sqlite3
        self.blob['change_tracking']={'generation':'c'*32,'version':2}
        self.blob['items'][0]['field_versions']={'ci':2,'review':1}
        self.publish();handler=self.handler()
        agent={'id':'a'*64,'session':'fixture','project':'/work/example',
               'server':'fixture','pane':'p1','terminal':'t1','cli':'claude'}
        endpoint='/api/project-prs?thread='+agent['id'];ack='/api/project-prs/action'
        request_id='00000000-0000-4000-8000-000000000001'
        with patch.object(server,'discover',return_value=[agent]),patch.object(server.subprocess,'run',side_effect=AssertionError('No collector')):
            first=self.request(handler,endpoint)[1]
            self.assertEqual(first['ack_policy'],'action')
            self.assertTrue(first['update_unseen']);self.assertEqual(first['items'][0]['updated_fields'],['review','ci'])
            marker={**self.blob['change_tracking'],'snapshot_id':first['snapshot_id'],'number':42,'action':'show-comments'}
            payload={'thread':agent['id'],**marker,'request_id':request_id}
            original=self.path.read_bytes()
            self.assertEqual(self.post(handler,ack,payload,False)[0],401)
            self.assertEqual(self.post(handler,ack,payload,headers={'Origin':'https://foreign.example'})[0],403)
            self.assertEqual(self.post(handler,ack,dict(payload,version=True))[0],400)
            self.assertEqual(self.post(handler,ack,dict(payload,extra=True))[0],400)
            self.assertEqual(self.post(handler,ack,dict(payload,thread='f'*64))[0],404)
            self.assertEqual(self.post(handler,ack,payload)[0],409,'A view alone has no accepted action receipt')
            self.assertEqual(self.post(handler,'/api/project-prs/seen',{'thread':agent['id'],**self.blob['change_tracking'],'snapshot_id':first['snapshot_id']})[0],409,'Older clients cannot clear on view')
            journal=server.SubmissionJournal(self.root/'state')
            with journal.connect() as db:
                db.execute('INSERT INTO requests (request_id,thread,payload,state,session_key,forwarded_at) VALUES (?,?,?,?,?,?)',
                           (request_id,agent['id'],json.dumps({'text':'Synthetic action','pr_action':marker}),'unknown','fixture',0))
            for state,forwarded in [('unknown',1),('rejected',1),('accepted',0),('discarded',1)]:
                with journal.connect() as db:db.execute('UPDATE requests SET state=?,forwarded_at=?',(state,forwarded))
                self.assertEqual(self.post(handler,ack,payload)[0],409,'Only confirmed forwarding qualifies')
            with journal.connect() as db:db.execute("UPDATE requests SET state='accepted',forwarded_at=?,created_at=?",(server.time.time(),server.time.time()))
            self.assertEqual(self.post(handler,ack,dict(payload,action='review'))[0],409,'Wrong action cannot reuse receipt')
            self.assertEqual(self.post(handler,ack,dict(payload,number=43))[0],409,'Wrong PR cannot reuse receipt')
            code,result=self.post(handler,ack,payload);self.assertEqual(code,200);self.assertEqual(result['handled_version'],2)
            self.assertEqual(self.path.read_bytes(),original,'Action acknowledgments never modify producer data')
            second=self.request(handler,endpoint)[1];self.assertFalse(second['update_unseen']);self.assertEqual(second['items'][0]['updated_fields'],[])
            self.assertFalse(self.request(handler,'/api/threads')[1]['project_pr_updates']['/work/example']['unseen'])
            self.blob['change_tracking']['version']=3;self.blob['items'][0]['field_versions']['ci']=3;self.publish()
            self.assertEqual(self.post(handler,ack,payload)[0],409,'Old action cannot clear a newer version')
            current=self.request(handler,endpoint)[1];self.assertTrue(current['update_unseen']);self.assertEqual(current['items'][0]['updated_fields'],['ci'])
            self.blob['stale']=True;self.publish();current=self.request(handler,endpoint)[1]
            bad={**payload,**self.blob['change_tracking'],'snapshot_id':current['snapshot_id']}
            self.assertEqual(self.post(handler,ack,bad)[0],409)
        restarted=self.handler()
        with patch.object(server,'discover',return_value=[agent]):
            current=self.request(restarted,endpoint)[1];self.assertEqual(current['items'][0]['handled_version'],2);self.assertTrue(current['update_unseen'])

    def eligible_merge(self):
        now = datetime.now(timezone.utc)
        marker = {'generation':'c'*32, 'version':2, 'snapshot_id':'d'*64, 'number':42, 'action':'merge'}
        row = self.blob['items'][0]
        row.update(head_sha='a'*40, viewer_is_author=False, base='main')
        snapshot = dict(self.blob, status='ok', truncated=False, snapshot_id=marker['snapshot_id'],
                        change_tracking={'generation':marker['generation'], 'version':2})
        ready = {'state':'ELIGIBLE', 'head_sha':row['head_sha'], 'base_sha':'b'*40, 'base_ref':'main',
                 'checked_at':now.isoformat(), 'expires_at':(now+timedelta(minutes=10)).isoformat(),
                 'reasons':['Normal requirements satisfied.'], 'policy_sha256':'c'*64, 'evidence_sha256':'d'*64,
                 'executor':{'state':'SUPPORTED', 'reasons':[]}, 'required_approvals':1,
                 'qualifying_approvals':1, 'conversation_required':False, 'unresolved':0}
        return snapshot, marker, row, ready

    def test_merge_rejects_conflicting_conversation_evidence(self):
        snapshot, marker, row, ready = self.eligible_merge()
        row['merge_readiness'] = ready
        for required, unresolved, policy, count in (
                (True, 1, True, 0),   # Required, unresolved, even if all outdated.
                (True, 0, False, 0),  # Policy alone conflicts, in either direction.
                (False, 0, True, 0),
                (False, 1, False, 0), # Exact counts matter even for optional resolution.
                (None, 0, False, 1)): # Unknown policy does not erase a complete count.
            row['review_resolution'] = {'head_sha':row['head_sha'], 'review_decision':'APPROVED',
                'complete':True, 'required':required, 'unresolved':unresolved, 'outdated':unresolved,
                'can_resolve':False}
            ready.update(conversation_required=policy, unresolved=count)
            with self.subTest(required=required, unresolved=unresolved, policy=policy, count=count, path='connector'):
                with self.assertRaises(ValueError):
                    connector.validate_snapshot(self.blob, self.blob['repository'])
            with self.subTest(required=required, unresolved=unresolved, policy=policy, count=count, path='server'):
                self.assertFalse(server.pr_action_matches(snapshot, marker))
                self.assertTrue(server.pr_action_matches(snapshot, dict(marker, action='review')))

    def test_merge_resolution_compatibility_and_last_good_fallback(self):
        snapshot, marker, row, ready = self.eligible_merge()
        row['merge_readiness'] = ready
        self.blob['change_tracking'] = snapshot['change_tracking']
        self.publish()
        self.assertIn('merge_readiness', self.read()['items'][0])  # Legacy: no resolution report.
        resolution = row['review_resolution'] = {'head_sha':row['head_sha'], 'review_decision':'APPROVED',
            'complete':True, 'required':False, 'unresolved':1, 'outdated':1, 'can_resolve':False}
        ready.update(unresolved=1)
        for required in (False, None):
            resolution.update(required=required)
            self.publish()
            current = self.read()
            self.assertEqual(current['items'][0]['review_resolution'], resolution)
            self.assertTrue(server.pr_action_matches(current, dict(marker, snapshot_id=current['snapshot_id'])))
        ready.update(conversation_required=True, unresolved=0)
        resolution.update(required=True, unresolved=0, outdated=0)
        self.publish()
        current = self.read()
        accepted = dict(marker, snapshot_id=current['snapshot_id'])
        self.assertTrue(server.pr_action_matches(current, accepted))
        resolution.update(unresolved=1)
        self.publish()
        fallback = self.read()
        self.assertEqual(fallback['status'], 'unavailable')
        self.assertNotIn('merge_readiness', fallback['items'][0])
        self.assertFalse(server.pr_action_matches(fallback, accepted))
        # Incomplete pagination cannot supply an exact total, but explicit
        # policy is still independent evidence. Unknown is not optional.
        resolution.update(complete=False, required=None)
        self.publish()
        partial = self.read()
        self.assertIsNone(partial['items'][0]['review_resolution']['required'])
        self.assertTrue(server.pr_action_matches(partial, dict(marker, snapshot_id=partial['snapshot_id'])))
        resolution.update(required=False)
        with self.assertRaises(ValueError):
            connector.validate_snapshot(self.blob, self.blob['repository'])
        self.assertFalse(server.pr_action_matches(snapshot, marker))

    def test_merge_send_rechecks_resolution_even_with_matching_snapshot_id(self):
        snapshot, marker, row, ready = self.eligible_merge()
        ready.update(conversation_required=True)
        row['merge_readiness'] = ready
        row['review_resolution'] = {'head_sha':row['head_sha'], 'review_decision':'APPROVED',
            'complete':True, 'required':True, 'unresolved':1, 'outdated':0, 'can_resolve':False}
        handler = self.handler()
        agent = {'id':'a'*64, 'session':'fixture', 'project':'/work/example',
                 'server':'fixture', 'pane':'p1', 'terminal':'t1', 'cli':'claude'}
        payload = {'thread':agent['id'], 'request_id':'00000000-0000-4000-8000-000000000003',
                   'text':'Synthetic merge action', 'pr_action':marker}
        with (patch.object(server, 'discover', return_value=[agent]),
              patch.object(connector.ProjectPRs, 'read', return_value=snapshot),
              patch.object(server.SubmissionJournal, 'send', return_value={'state':'accepted'}) as send):
            self.assertEqual(self.post(handler, '/api/send', payload)[0], 409)
            send.assert_not_called()
            row['review_resolution']['unresolved'] = 0
            self.assertEqual(self.post(handler, '/api/send', payload)[0], 200)
            send.assert_called_once()

    def test_merge_action_rechecks_current_readiness_not_ownership(self):
        snapshot, marker, row, ready = self.eligible_merge()
        now = datetime.now(timezone.utc)
        self.assertFalse(server.pr_action_matches(snapshot, marker))
        self.assertTrue(server.pr_action_matches(snapshot, dict(marker, action='review')))
        row['merge_readiness'] = ready
        for own in (False, True):
            row['viewer_is_author'] = own
            self.assertTrue(server.pr_action_matches(snapshot, marker))
        del row['viewer_is_author']
        row['base'] = '?'  # Display text, not a trusted short ref.
        self.assertTrue(server.pr_action_matches(snapshot, marker))
        for change in ({'executor':{'state':'UNKNOWN', 'reasons':[]}}, {'state':'BLOCKED'},
                       {'head_sha':'f'*40}, {'base_ref':'../invalid'}, {'qualifying_approvals':0},
                       {'checked_at':(now-timedelta(minutes=2)).isoformat(),
                        'expires_at':(now-timedelta(minutes=1)).isoformat()}):
            row['merge_readiness'] = dict(ready, **change)
            with self.subTest(change=change):
                self.assertFalse(server.pr_action_matches(snapshot, marker))
        row['merge_readiness'] = ready
        row['merge_status'] = {'state':'CONFLICTING', 'head_sha':row['head_sha'], 'base_ref':'main',
                               'base_sha':ready['base_sha'], 'can_update':True}
        self.assertFalse(server.pr_action_matches(snapshot, marker))
        row['merge_status'].update(state='CLEAN', base_ref='other')
        self.assertFalse(server.pr_action_matches(snapshot, marker))
        row['merge_status'].update(base_ref='main', can_update=False)
        self.assertTrue(server.pr_action_matches(snapshot, marker))

    def test_action_send_metadata_requires_exact_current_fresh_snapshot(self):
        self.blob['change_tracking']={'generation':'c'*32,'version':2}
        self.blob['items'][0]['field_versions']={'review':2}
        self.publish();handler=self.handler()
        agent={'id':'a'*64,'session':'fixture','project':'/work/example',
               'server':'fixture','pane':'p1','terminal':'t1','cli':'claude'}
        request_id='00000000-0000-4000-8000-000000000002'
        with patch.object(server,'discover',return_value=[agent]),patch.object(server.SubmissionJournal,'send',return_value={'thread':agent['id'],'request_id':request_id,'state':'accepted'}) as send:
            snapshot=self.request(handler,'/api/project-prs?thread='+agent['id'])[1]
            marker={**self.blob['change_tracking'],'snapshot_id':snapshot['snapshot_id'],'number':42,'action':'review'}
            payload={'thread':agent['id'],'request_id':request_id,'text':'Synthetic PR action','pr_action':marker}
            self.assertEqual(self.post(handler,'/api/send',payload)[0],200)
            self.assertEqual(send.call_args.args[0]['pr_action'],marker)
            for changes in ({'version':1},{'number':43},{'generation':'d'*32},{'snapshot_id':'e'*64},{'action':'merge --admin'}):
                before=send.call_count
                self.assertEqual(self.post(handler,'/api/send',dict(payload,pr_action={**marker,**changes}))[0],409)
                self.assertEqual(send.call_count,before,'Invalid action evidence never forwards a prompt')
            self.blob['stale']=True;self.publish()
            marker['snapshot_id']=self.request(handler,'/api/project-prs?thread='+agent['id'])[1]['snapshot_id']
            before=send.call_count
            self.assertEqual(self.post(handler,'/api/send',dict(payload,pr_action=marker))[0],409)
            self.assertEqual(send.call_count,before)

    def test_documented_public_producer_is_executable_and_self_contained(self):
        import re
        documentation = (ROOT / 'docs/connectors.md').read_text()
        source = re.search(r'```python\n(.*?)\n```', documentation, re.DOTALL)[1]
        example = json.loads(re.search(r'```json\n(.*?)\n```', documentation, re.DOTALL)[1])
        namespace = {}
        exec(compile(source, 'docs/connectors.md', 'exec'), namespace)
        namespace['publish_prs'](self.inbox, 'example', example)
        self.assertEqual(json.loads(self.path.read_text()), example)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(list(self.project.glob('.prs-*')), [])
        for key in ('../escape', '/absolute', '', 'with space'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                namespace['publish_prs'](self.inbox, key, example)

    def test_native_optional_error_guard_precedes_tunnel_reset(self):
        source = (ROOT / 'src-tauri/src/main.rs').read_text()
        self.assertIn('path.starts_with("/api/project-prs?")', source)
        block = source[source.index('async fn get_json('):source.index('fn valid_rename(')]
        self.assertLess(block.index('if optional_read_error(&path, &error)'), block.index('connection.stop()'))
        self.assertIn('fn optional_view_errors_do_not_reset_tunnel()', source)
        # Source-level integration guard only; not a substitute for cargo test.

    def test_packaging_has_no_external_connector_dependency(self):
        source = (ROOT / 'connectors.py').read_text()
        self.assertNotIn('from_dashboard', source)
        self.assertNotIn('subprocess', source.split('"""', 2)[-1])
        self.assertNotIn('urllib.request', source)
        self.assertTrue((ROOT / 'connectors.py').is_file())


class MultiRepositoryConnectorTests(unittest.TestCase):
    """One landed file, independently scoped repositories and action receipts."""
    write_config = ConnectorTests.write_config
    publish = ConnectorTests.publish
    read = ConnectorTests.read
    handler = ConnectorTests.handler
    request = ConnectorTests.request
    post = ConnectorTests.post

    def setUp(self):
        ConnectorTests.setUp(self)
        first = copy.deepcopy(self.blob)
        first.update(truncated=False, change_tracking={'generation':'c' * 32, 'version':2})
        first['items'][0].update(head_sha='a' * 40, ci='running', field_versions={'ci':2},
                                 attention_fields=['ci'])
        second = copy.deepcopy(first)
        second.update(repository='forge.example/example/tools',
                      change_tracking={'generation':'d' * 32, 'version':7})
        second['items'][0].update(url='https://forge.example/example/tools/pull/42',
                                  head_sha='b' * 40, ci='failure', review='changes 0/1',
                                  field_versions={'review':7}, attention_fields=['review'])
        self.blob = {'schema_version':2, 'repositories':[first, second]}
        self.repos = tuple(section['repository'] for section in self.blob['repositories'])
        self.settings['projects'][0].pop('repository')
        self.settings['projects'][0]['repositories'] = list(self.repos)
        self.write_config()
        self.publish()
        self.reader = connector.ProjectPRs(self.config)
        self.agent = {'id':'a' * 64, 'session':'fixture', 'project':'/work/example',
                      'server':'fixture', 'pane':'p1', 'terminal':'t1', 'cli':'claude'}
        self.endpoint = '/api/project-prs?thread=' + self.agent['id']

    @staticmethod
    def marker(section):
        return {**section['change_tracking'], 'snapshot_id':section['snapshot_id'],
                'number':42, 'action':'show-comments'}

    def receipt(self, marker, request_id='00000000-0000-4000-8000-000000000041'):
        journal = server.SubmissionJournal(self.root / 'state')
        with journal.connect() as db:
            db.execute('INSERT INTO requests (request_id,thread,payload,state,session_key,forwarded_at,created_at) '
                       'VALUES (?,?,?,?,?,?,?)', (request_id, self.agent['id'],
                           json.dumps({'text':'Synthetic PR request', 'pr_action':marker}),
                           'accepted', self.agent['session'], server.time.time(), server.time.time()))
        return {'thread':self.agent['id'], 'request_id':request_id, **marker}

    def test_my_review_explanations_do_not_cross_repository_sections(self):
        self.blob['repositories'][0]['items'][0].update(my_review='RE-REVIEW R2', my_review_tooltip='First repository: round 2 requested; 1 round completed.')
        self.blob['repositories'][1]['items'][0].update(my_review='WAITING R3', my_review_tooltip='Second repository: waiting for author; 3 rounds completed.')
        self.publish()
        result = self.read()
        for section, source in zip(connector.snapshot_sections(result), self.blob['repositories']):
            self.assertEqual(section['items'][0]['my_review_tooltip'], source['items'][0]['my_review_tooltip'])
            self.assertEqual(section['items'][0]['my_review'], source['items'][0]['my_review'])
        self.path.unlink()
        fallback = self.read()
        self.assertEqual(fallback['status'], 'unavailable')
        self.assertEqual([s['items'][0]['my_review_tooltip'] for s in fallback['repositories']],
                         [s['items'][0]['my_review_tooltip'] for s in self.blob['repositories']])

    def test_approval_presentation_does_not_cross_repository_sections(self):
        for section, state in zip(self.blob['repositories'], ('clean', 'followups')):
            row = section['items'][0]
            row['approval_presentation'] = {'head_sha': row['head_sha'], 'review_decision': 'APPROVED',
                                            'state': state, 'summary': section['repository'] + ' assessment.'}
        self.publish()
        result = self.read()
        self.assertEqual([s['items'][0]['approval_presentation']['state'] for s in result['repositories']],
                         ['clean', 'followups'])
        self.path.unlink()
        self.assertEqual(self.read()['status'], 'unavailable')
        for section, source in zip(self.read()['repositories'], self.blob['repositories']):
            self.assertEqual(section['items'][0]['approval_presentation'], source['items'][0]['approval_presentation'])

    def test_multi_api_has_independent_sections_and_no_aggregate_action_identity(self):
        original = self.path.read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No collection')):
            result = self.read()
        self.assertEqual(result['repository'], None)
        self.assertEqual(result['items'], [])
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['stale'])
        self.assertFalse(result['truncated'])
        for key in ('change_tracking', 'snapshot_id', 'schema_version'):
            self.assertNotIn(key, result)
        first, second = connector.snapshot_sections(result)
        self.assertEqual([section['repository'] for section in result['repositories']], list(self.repos))
        self.assertNotEqual(first['snapshot_id'], second['snapshot_id'])
        for section, source in zip((first, second), self.blob['repositories']):
            self.assertEqual(section['status'], 'ok')
            self.assertEqual(section['change_tracking'], source['change_tracking'])
            self.assertEqual(section['items'][0]['number'], 42)
            self.assertEqual(section['items'][0]['head_sha'], source['items'][0]['head_sha'])
            self.assertEqual(section['items'][0]['ci'], source['items'][0]['ci'])
            self.assertRegex(section['snapshot_id'], r'^[a-f0-9]{64}$')
        self.assertEqual(self.read(), result)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertNotIn(str(self.inbox), json.dumps(result))
        self.publish()
        reexported = self.read()
        for old, new in zip(result['repositories'], reexported['repositories']):
            self.assertNotEqual(old['snapshot_id'], new['snapshot_id'])
            self.assertEqual(old['updated_at'], new['updated_at'])

    def test_recently_merged_sections_allow_same_number_only_across_repositories(self):
        first, second = self.blob['repositories']
        first['recently_merged'] = [recent_row(first)]
        second['recently_merged'] = [recent_row(second)]
        self.publish()
        result = self.read()
        for source, section in zip(self.blob['repositories'], result['repositories']):
            self.assertEqual(section['recently_merged'], source['recently_merged'])
            self.assertEqual([row['number'] for row in section['recently_merged']], [41])
        self.assertEqual(self.reader.counts(['/work/example']), {'/work/example':2})
        # History in one repository may have the same number as a sibling's active PR.
        second['recently_merged'] = [recent_row(second, 43)]
        second['items'][0].update(number=41, url='https://' + second['repository'] + '/pull/41')
        self.publish()
        self.assertEqual(self.read()['status'], 'ok')
        for changed in ('duplicate', 'collision', 'cross-repository-url'):
            bad = copy.deepcopy(self.blob)
            if changed == 'duplicate':
                bad['repositories'][0]['recently_merged'] *= 2
            elif changed == 'collision':
                bad['repositories'][0]['recently_merged'] = [recent_row(first, 42)]
            else:
                bad['repositories'][0]['recently_merged'][0]['url'] = 'https://' + second['repository'] + '/pull/41'
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                connector.validate_envelope(bad, self.repos)
        del first['recently_merged']
        self.publish()
        result = self.read()
        self.assertEqual(result['repositories'][0]['recently_merged'], [])
        self.assertEqual(result['repositories'][1]['recently_merged'], second['recently_merged'])

    def test_recently_merged_envelope_budget_counts_active_and_history_before_expiry(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        for section in self.blob['repositories']:
            section['updated_at'] = (now - timedelta(days=4)).isoformat()
            section['recently_merged'] = [recent_row(section, number) for number in range(100, 149)]
        with patch.object(connector, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            self.publish()
            result = self.read()
            self.assertEqual(result['status'], 'stale')
            self.assertEqual([len(section['recently_merged']) for section in result['repositories']], [0, 0])
            self.blob['repositories'][1]['recently_merged'].append(recent_row(self.blob['repositories'][1], 149))
            with self.assertRaises(ValueError):
                connector.validate_envelope(self.blob, self.repos)
            self.publish()
            self.assertEqual(self.read()['status'], 'unavailable', 'Expired rows still consume the landed input budget')
        # The shared byte limit applies once to both sections, not once per repository.
        for section in self.blob['repositories']:
            section['recently_merged'] = []
            section['unused'] = 'x' * (connector.MAX_SNAPSHOT // 2)
        self.publish()
        self.assertGreater(self.path.stat().st_size, connector.MAX_SNAPSHOT)
        self.assertEqual(self.read()['status'], 'unavailable')

    def test_recently_merged_sibling_failures_and_busy_cache_never_resurrect_expired_rows(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        for section in self.blob['repositories']:
            section['updated_at'] = now.isoformat()
            section['recently_merged'] = [recent_row(section, merged_at=now - timedelta(hours=71))]
        self.publish()
        with patch.object(connector, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            good = self.read()
            self.assertEqual([len(section['recently_merged']) for section in good['repositories']], [1, 1])
            clock.now.return_value = now + timedelta(hours=1, microseconds=1)
            # Bad active metadata in one sibling makes the envelope unavailable.
            self.blob['repositories'][1]['items'][0]['number'] = False
            self.publish()
            result = self.read()
            self.assertEqual(result['status'], 'unavailable')
            for source, section in zip(good['repositories'], result['repositories']):
                self.assertEqual(section['recently_merged'], [])
                self.assertEqual(section['items'], source['items'])
                self.assertEqual(section['updated_at'], source['updated_at'])
                self.assertEqual(section['snapshot_id'], source['snapshot_id'])
            self.reader.lock.acquire()
            try:
                blocked = self.read()
            finally:
                self.reader.lock.release()
            self.assertEqual([section['recently_merged'] for section in blocked['repositories']], [[], []])
            self.path.unlink()
            self.assertEqual([section['recently_merged'] for section in self.read()['repositories']], [[], []])
            self.blob['repositories'][1]['items'][0]['number'] = 42
            self.publish()
            self.assertEqual([section['recently_merged'] for section in self.read()['repositories']], [[], []])
        self.assertEqual([len(section['recently_merged']) for section in good['repositories']], [1, 1])

    def test_recently_merged_multi_is_passive_and_acknowledges_only_active_repository_rows(self):
        first, second = self.blob['repositories']
        first['items'][0]['attention_fields'] = []
        second['items'][0]['attention_fields'] = []
        for section in self.blob['repositories']:
            section['recently_merged'] = [recent_row(section)]
        self.publish()
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            result = self.request(handler, self.endpoint)[1]
            self.assertFalse(result['update_unseen'])
            for section in result['repositories']:
                self.assertFalse(section['update_unseen'])
                self.assertEqual(set(section['recently_merged'][0]), connector.RECENT_MERGE_FIELDS)
                marker = {**self.marker(section), 'number':41}
                self.assertIsNone(connector.action_snapshot(result, marker))
                payload = self.receipt(marker, '00000000-0000-4000-8000-0000000000' +
                                       ('51' if section['repository'] == self.repos[0] else '52'))
                self.assertEqual(self.post(handler, '/api/project-prs/action', payload)[0], 409)
            listing = self.request(handler, '/api/threads')[1]
            self.assertEqual(listing['project_pr_counts'], {'/work/example':2})
            self.assertTrue(all(not section['unseen'] for section in
                                listing['project_pr_updates']['/work/example']['repositories']))
            # Moving an active row to passive history removes its action eligibility.
            first['recently_merged'].append(recent_row(first, 42))
            first['items'] = []
            self.publish()
            result = self.request(handler, self.endpoint)[1]
            marker = self.marker(result['repositories'][0])
            self.assertIsNone(connector.action_snapshot(result, marker))
            self.assertEqual(self.request(handler, '/api/threads')[1]['project_pr_counts'], {'/work/example':1})

    def test_child_identity_is_repo_qualified_not_section_position(self):
        # Even a shared producer generation/version cannot confuse overlapping PR numbers.
        self.blob['repositories'][1]['change_tracking'] = {'generation':'c' * 32, 'version':2}
        self.blob['repositories'][1]['items'][0]['field_versions'] = {'review':2}
        self.publish()
        result = self.read()
        first, second = result['repositories']
        file_info = self.path.stat()
        for section in result['repositories']:
            identity = ('example', file_info.st_dev, file_info.st_ino, file_info.st_mtime_ns,
                        file_info.st_ctime_ns, file_info.st_size, section['repository'])
            self.assertEqual(section['snapshot_id'], connector.hashlib.sha256(repr(identity).encode()).hexdigest())
        marker = self.marker(first)
        self.assertIs(connector.action_snapshot(result, marker), first)
        self.assertNotEqual(first['snapshot_id'], second['snapshot_id'])
        self.assertIs(connector.action_snapshot(result, {**marker, 'snapshot_id':second['snapshot_id']}), second)

    def test_configuration_is_exclusive_canonical_unique_and_bounded(self):
        valid = copy.deepcopy(self.settings)
        invalid = [[], [self.repos[0]] * 2, list(self.repos) * 5, 'not-a-list', None,
                   ['GitHub.com/example/project'], ['github.com/example/../project'],
                   [self.repos[0], {}], [self.repos[0], None]]
        for repos in invalid:
            self.settings = copy.deepcopy(valid)
            self.settings['projects'][0]['repositories'] = repos
            self.write_config()
            with self.subTest(repositories=repos), self.assertRaises(ValueError):
                connector.ProjectPRs(self.config)
        self.settings = copy.deepcopy(valid)
        self.settings['projects'][0]['repository'] = self.repos[0]
        self.write_config()
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)
        self.settings = copy.deepcopy(valid)
        self.settings['projects'][0]['repositories'] = ['forge.example/example/repo' + str(i) for i in range(8)]
        self.write_config()
        self.assertEqual(len(connector.ProjectPRs(self.config).project_mapping('/work/example')[1]), 8)
        self.settings['projects'][0]['repositories'].append('forge.example/example/ninth')
        self.write_config()
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)

    def test_shared_inbox_key_requires_same_mapping_and_preserves_alias_cache(self):
        self.settings['projects'].append({'root':'/work/alias', 'key':'example',
                                         'repositories':list(reversed(self.repos))})
        self.write_config()
        reader = connector.ProjectPRs(self.config)
        with patch.object(reader, 'read', wraps=reader.read) as read:
            self.assertEqual(reader.counts(['/work/example', '/work/alias']),
                             {'/work/example':2, '/work/alias':2})
        self.assertEqual(read.call_count, 1)
        self.settings['projects'][1]['repositories'] = [self.repos[0]]
        self.write_config()
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)
        self.settings['projects'][1].pop('repositories')
        self.settings['projects'][1]['repository'] = self.repos[0]
        self.write_config()
        with self.assertRaises(ValueError):
            connector.ProjectPRs(self.config)

    def test_envelope_exact_allowlist_rejects_missing_extra_duplicate_and_cross_repo_urls(self):
        good = copy.deepcopy(self.blob)
        invalid = []
        for changes in ({'schema_version':1}, {'schema_version':True}, {'repositories':None},
                        {'repositories':[]}, {'repositories':good['repositories'][:1]},
                        {'repositories':good['repositories'] + [good['repositories'][0]]},
                        {'repositories':[good['repositories'][0]] * 2},
                        {'items':[]}, {'change_tracking':{'generation':'c' * 32, 'version':2}}):
            invalid.append(good | changes)
        extra = copy.deepcopy(good)
        extra['repositories'][1]['repository'] = 'forge.example/example/unmapped'
        invalid.append(extra)
        for field in ('schema_version', 'repository', 'updated_at', 'stale', 'truncated', 'items'):
            bad = copy.deepcopy(good)
            del bad['repositories'][1][field]
            invalid.append(bad)
        cross_repo = copy.deepcopy(good)
        cross_repo['repositories'][0]['items'][0]['url'] = good['repositories'][1]['items'][0]['url']
        invalid.append(cross_repo)
        unmapped_url = copy.deepcopy(good)
        unmapped_url['repositories'][1]['items'][0]['url'] = 'https://forge.example/example/unmapped/pull/42'
        invalid.append(unmapped_url)
        wrong_case = copy.deepcopy(good)
        wrong_case['repositories'][1]['repository'] = self.repos[1].upper()
        invalid.append(wrong_case)
        nested = copy.deepcopy(good)
        nested['repositories'][1] = copy.deepcopy(good)
        invalid.append(nested)
        before = self.read()
        for index, blob in enumerate(invalid):
            with self.subTest(case=index), self.assertRaises(ValueError):
                connector.validate_envelope(blob, self.repos)
            self.blob = blob
            self.publish()
            cached = self.read()
            self.assertEqual(cached['status'], 'unavailable')
            self.assertEqual([s['items'] for s in cached['repositories']],
                             [s['items'] for s in before['repositories']])
            self.assertTrue(all(s['stale'] and s['status'] == 'unavailable' for s in cached['repositories']))

    def test_aggregate_row_limit_and_shared_byte_limit(self):
        for section in self.blob['repositories']:
            row = section['items'][0]
            section['items'] = [{**row, 'number':number,
                                 'url':'https://' + section['repository'] + '/pull/' + str(number)}
                                for number in range(1, 51)]
        self.publish()
        self.assertEqual(sum(len(s['items']) for s in self.read()['repositories']), 100)
        second = self.blob['repositories'][1]
        second['items'].append({**second['items'][0], 'number':51,
                                'url':'https://' + second['repository'] + '/pull/51'})
        self.publish()
        self.assertEqual(self.read()['status'], 'unavailable', 'Reject 101 total rows even with bounded sections')
        for section in self.blob['repositories']:
            section['items'] = []
        self.blob['repositories'][0]['items'] = [
            {'number':number, 'url':'https://' + self.repos[0] + '/pull/' + str(number), 'state':'OPEN'}
            for number in range(1, 102)]
        with self.assertRaises(ValueError):
            connector.validate_envelope(self.blob, self.repos)
        self.blob['repositories'][0]['items'] = []
        # Ignored section metadata still counts toward the one landed-file byte cap.
        for section in self.blob['repositories']:
            section['unused'] = 'x' * (connector.MAX_SNAPSHOT // 2)
        self.publish()
        self.assertGreater(self.path.stat().st_size, connector.MAX_SNAPSHOT)
        self.assertEqual(self.read()['status'], 'unavailable')

    def test_one_repo_envelope_stays_multi_and_v1_configuration_stays_v1(self):
        self.settings['projects'][0]['repositories'] = [self.repos[0]]
        self.blob['repositories'] = self.blob['repositories'][:1]
        self.write_config()
        self.publish()
        reader = connector.ProjectPRs(self.config)
        result = reader.read('/work/example')
        self.assertEqual(len(result['repositories']), 1)
        self.assertIsNone(result['repository'])
        section_blob = copy.deepcopy(self.blob['repositories'][0])
        self.blob = section_blob
        self.publish()
        self.assertEqual(reader.read('/work/example')['status'], 'unavailable', 'Multi mappings require an envelope')
        self.settings['projects'][0].pop('repositories')
        self.settings['projects'][0]['repository'] = self.repos[0]
        self.write_config()
        reader = connector.ProjectPRs(self.config)
        single = reader.read('/work/example')
        self.assertEqual(single['status'], 'ok')
        self.assertNotIn('repositories', single)
        self.assertEqual(connector.snapshot_sections(single), [single])
        self.assertIs(connector.action_snapshot(single, self.marker(single)), single)
        self.blob = {'schema_version':2, 'repositories':[section_blob]}
        self.publish()
        self.assertEqual(reader.read('/work/example')['status'], 'unavailable', 'V1 mappings do not opt into schema 2')

    def test_sections_gate_freshness_independently_and_unavailable_gates_all(self):
        second = self.blob['repositories'][1]
        for changes in ({'stale':True}, {'updated_at':(datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()},
                        {'updated_at':(datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()},
                        {'truncated':True}):
            original = copy.deepcopy(second)
            second.update(changes)
            self.publish()
            result = self.read()
            first_api, second_api = result['repositories']
            self.assertIs(connector.action_snapshot(result, self.marker(first_api)), first_api)
            self.assertIsNone(connector.action_snapshot(result, self.marker(second_api)))
            if second_api['stale']:
                self.assertEqual(result['status'], 'stale')
                self.assertTrue(result['stale'])
            self.assertEqual(result['truncated'], second_api['truncated'])
            second.clear()
            second.update(original)
        self.publish()
        good = self.read()
        self.path.unlink()
        for unavailable in (self.read(),):
            self.assertEqual(unavailable['status'], 'unavailable')
            for old, child in zip(good['repositories'], unavailable['repositories']):
                self.assertEqual(child['snapshot_id'], old['snapshot_id'])
                self.assertEqual(child['updated_at'], old['updated_at'])
                self.assertIsNone(connector.action_snapshot(unavailable, self.marker(child)))
        self.reader.lock.acquire()
        try:
            blocked = self.read()
        finally:
            self.reader.lock.release()
        self.assertTrue(all(section['status'] == 'unavailable' for section in blocked['repositories']))
        self.assertTrue(all(section['status'] == 'ok' for section in self.reader.last_good['example']['repositories']))

    def test_action_selector_requires_exact_unique_child_and_never_root_identity(self):
        result = self.read()
        first, second = result['repositories']
        marker = self.marker(first)
        for changes in ({'generation':second['change_tracking']['generation']},
                        {'version':second['change_tracking']['version']}, {'number':43},
                        {'snapshot_id':second['snapshot_id']}, {'snapshot_id':'f' * 64},
                        {'snapshot_id':None}, {'number':True}, {'version':True}):
            self.assertIsNone(connector.action_snapshot(result, marker | changes))
            self.assertFalse(server.pr_action_matches(result, marker | changes))
        self.assertTrue(server.pr_action_matches(result, marker))
        self.assertIsNone(connector.action_snapshot(result, {}))
        self.assertIsNone(connector.action_snapshot(None, marker))
        self.assertEqual(connector.snapshot_sections(None), [])
        ambiguous = {**result, 'repositories':[first, copy.deepcopy(first)]}
        self.assertIsNone(connector.action_snapshot(ambiguous, marker))
        fake_root = {**result, 'snapshot_id':'f' * 64, 'change_tracking':first['change_tracking'],
                     'items':first['items']}
        self.assertIsNone(connector.action_snapshot(fake_root, marker | {'snapshot_id':'f' * 64}))

    def test_api_sidebar_and_ack_keep_repo_watermarks_isolated(self):
        handler = self.handler()
        before = self.path.read_bytes()
        with patch.object(server, 'discover', return_value=[self.agent]), \
                patch.object(server.subprocess, 'run', side_effect=AssertionError('No producer or repository operations')):
            result = self.request(handler, self.endpoint)[1]
            self.assertTrue(result['update_unseen'])
            self.assertNotIn('change_tracking', result)
            first, second = result['repositories']
            self.assertEqual(first['items'][0]['updated_fields'], ['ci'])
            self.assertEqual(second['items'][0]['updated_fields'], ['review'])
            listing = self.request(handler, '/api/threads')[1]
            self.assertEqual(listing['project_pr_counts'], {'/work/example':2})
            expected = {'repositories':[{'repository':section['repository'], **section['change_tracking'], 'unseen':True}
                                        for section in result['repositories']]}
            self.assertEqual(listing['project_pr_updates']['/work/example'], expected)
            self.assertEqual(listing['project_pr_revisions']['/work/example'],
                             [[section['snapshot_id'], section['status']] for section in (first, second)])
            marker = self.marker(first)
            payload = self.receipt(marker)
            code, reply = self.post(handler, '/api/project-prs/action', payload)
            self.assertEqual(code, 200)
            self.assertEqual(reply, {'repository':self.repos[0], 'change_tracking':first['change_tracking'],
                                     'ack_policy':'action', 'number':42, 'handled_version':2, 'update_unseen':False})
            current = self.request(handler, self.endpoint)[1]
            first, second = current['repositories']
            self.assertFalse(first['update_unseen'])
            self.assertTrue(second['update_unseen'])
            self.assertTrue(current['update_unseen'])
            self.assertEqual(first['items'][0]['handled_version'], 2)
            self.assertEqual(second['items'][0]['handled_version'], 0)
            self.assertEqual(second['items'][0]['updated_fields'], ['review'])
            updates = self.request(handler, '/api/threads')[1]['project_pr_updates']['/work/example']['repositories']
            self.assertEqual([section['unseen'] for section in updates], [False, True])
            # An accepted first-repo receipt cannot acknowledge another repo's overlapping #42.
            forged = {**payload, **self.marker(second)}
            self.assertEqual(self.post(handler, '/api/project-prs/action', forged)[0], 409)
            second_payload = self.receipt(self.marker(second), '00000000-0000-4000-8000-000000000042')
            code, reply = self.post(handler, '/api/project-prs/action', second_payload)
            self.assertEqual(code, 200)
            self.assertEqual(reply['repository'], self.repos[1])
            self.assertEqual(reply['handled_version'], 7)
            self.assertFalse(self.request(handler, self.endpoint)[1]['update_unseen'])
            self.assertEqual(self.path.read_bytes(), before)
        restarted = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            restored = self.request(restarted, self.endpoint)[1]
            self.assertEqual([s['items'][0]['handled_version'] for s in restored['repositories']], [2, 7])
            self.assertFalse(restored['update_unseen'])

    def test_same_generation_version_and_number_still_acknowledge_only_selected_repo(self):
        first, second = self.blob['repositories']
        second['change_tracking'] = dict(first['change_tracking'])
        second['items'][0]['field_versions'] = {'review':first['change_tracking']['version']}
        self.publish()
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            result = self.request(handler, self.endpoint)[1]
            first_api, second_api = result['repositories']
            first_marker, second_marker = self.marker(first_api), self.marker(second_api)
            self.assertEqual({k:v for k,v in first_marker.items() if k != 'snapshot_id'},
                             {k:v for k,v in second_marker.items() if k != 'snapshot_id'})
            payload = self.receipt(first_marker)
            self.assertEqual(self.post(handler, '/api/project-prs/action', payload)[0], 200)
            current = self.request(handler, self.endpoint)[1]
            self.assertEqual([s['items'][0]['handled_version'] for s in current['repositories']], [2, 0])
            self.assertEqual([s['update_unseen'] for s in current['repositories']], [False, True])
            self.assertEqual(self.post(handler, '/api/project-prs/action',
                                       {**payload, **second_marker})[0], 409)
            journal = server.SubmissionJournal(self.root / 'state')
            with journal.connect() as db:
                rows = db.execute('SELECT repository,generation,number,handled_version FROM connector_actions').fetchall()
            self.assertEqual([tuple(row) for row in rows], [(self.repos[0], 'c' * 32, 42, 2)])

    def test_stale_sibling_does_not_block_fresh_send_or_ack_but_selected_stale_rejects(self):
        self.blob['repositories'][1]['stale'] = True
        self.publish()
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            result = self.request(handler, self.endpoint)[1]
            self.assertEqual(result['status'], 'stale')
            first, second = result['repositories']
            request_id = '00000000-0000-4000-8000-000000000043'
            marker = self.marker(first)
            prompt = {'thread':self.agent['id'], 'request_id':request_id,
                      'text':'Synthetic PR request', 'pr_action':marker}
            with patch.object(server.SubmissionJournal, 'send', return_value={
                    'thread':self.agent['id'], 'request_id':request_id, 'state':'accepted'}) as send:
                self.assertEqual(self.post(handler, '/api/send', prompt)[0], 200)
                self.assertEqual(send.call_args.args[0], prompt)
                self.assertEqual(self.post(handler, '/api/send', {**prompt, 'pr_action':self.marker(second)})[0], 409)
                self.assertEqual(send.call_count, 1)
            first_payload = self.receipt(marker, request_id)
            self.assertEqual(self.post(handler, '/api/project-prs/action', first_payload)[0], 200)
            second_payload = self.receipt(self.marker(second))
            self.assertEqual(self.post(handler, '/api/project-prs/action', second_payload)[0], 409)
            self.path.unlink()
            self.assertEqual(self.post(handler, '/api/project-prs/action', first_payload)[0], 409)

    def test_decorate_and_summaries_preserve_waiting_legacy_and_empty_semantics(self):
        first, second = self.blob['repositories']
        first['items'][0]['attention_fields'] = []
        second.pop('change_tracking')
        second['items'][0].pop('field_versions')
        self.publish()
        journal = server.SubmissionJournal(self.root / 'journal-state')
        views = server.connector_views.Store(journal)
        raw = self.read()
        original = copy.deepcopy(raw)
        result = views.decorate(raw)
        self.assertEqual(raw, original)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(result['repositories'][0]['items'][0]['updated_fields'], ['ci'])
        self.assertEqual(result['repositories'][1]['items'][0]['updated_fields'], [])
        counts, updates = self.reader.summaries(['/work/example', '/work/example/src'], views)
        self.assertEqual(counts, {'/work/example':2, '/work/example/src':2})
        self.assertEqual(updates['/work/example'], {'repositories':[{
            'repository':self.repos[0], 'generation':'c' * 32, 'version':2, 'unseen':False}]})
        for section in self.blob['repositories']:
            section['items'] = []
        self.publish()
        self.assertEqual(self.reader.counts(['/work/example']), {'/work/example':0})
        self.path.unlink()
        self.assertEqual(self.reader.counts(['/work/example']), {})

    def test_schema_two_does_not_broaden_code_manifest_repository_access(self):
        # The unchanged code viewer expects one exact string repo, not a tuple allowlist.
        mapping = self.reader.project_mapping('/work/example')
        self.assertIsInstance(mapping[1], tuple)
        manifest = {'schema_version':1, 'repository':self.repos[0], 'sources':[], 'references':[]}
        with self.assertRaises(ValueError):
            server.code_viewer.validate_manifest(json.dumps(manifest).encode(), mapping[1])


if __name__ == '__main__':
    unittest.main()
