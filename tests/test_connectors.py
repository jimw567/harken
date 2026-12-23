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
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('connector_server', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
connector = server.connectors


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
                    'address-comments', 'commit-push', 'resolve-comments', 'resolve-conflicts'}
        self.assertEqual(server.PR_ACTIONS, expected)
        action = {'generation':'a' * 32, 'version':1, 'snapshot_id':'b' * 64,
                  'number':42, 'action':'resolve-conflicts'}
        self.assertEqual(server.validate_pr_action(action), action)
        for name in ('resolve_conflicts', 'Resolve-conflicts', 'resolve-conflicts ',
                     'resolve-conflicts --all', 'resolve-conflicts\n', 'merge', '', None, True, [], {}):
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
        with patch.object(server, 'ThreadingHTTPServer', FakeServer), patch.object(server, 'BackgroundShellIndex', return_value=no_shells), patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43), patch('sys.stdout', io.StringIO()):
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
            for changes in ({'version':1},{'number':43},{'generation':'d'*32},{'snapshot_id':'e'*64},{'action':'merge'}):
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


if __name__ == '__main__':
    unittest.main()
