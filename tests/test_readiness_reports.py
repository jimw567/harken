"""Organization-neutral supplied report validation; no forge/client operations."""
import copy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('readiness_connectors', Path(__file__).resolve().parents[1] / 'connectors.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
NOW = datetime.now(timezone.utc)


def reports():
    return {'state': 'OPEN', 'head_sha': 'a' * 40,
        'approval_classification': {'state': 'unknown', 'head_sha': 'a' * 40, 'review_decision': 'APPROVED',
            'summary': 'Original assessment unavailable.', 'checked_at': NOW.isoformat(),
            'review_ids': [8], 'evidence_sha256': None},
        'merge_readiness': {'state': 'ELIGIBLE', 'head_sha': 'a' * 40, 'base_sha': 'b' * 40,
            'base_ref': 'main', 'checked_at': NOW.isoformat(), 'expires_at': (NOW + timedelta(minutes=15)).isoformat(),
            'reasons': ['Normal requirements satisfied.'], 'policy_sha256': 'c' * 64, 'evidence_sha256': 'd' * 64,
            'executor': {'state': 'UNSUPPORTED', 'reasons': ['Submission does not support this policy.']},
            'required_approvals': 1, 'qualifying_approvals': 1, 'conversation_required': False, 'unresolved': 0}}


class ReportTests(unittest.TestCase):
    def test_valid_eligible_distinguishes_unknown_classification_and_executor(self):
        result = module.readiness_reports(reports(), NOW)
        self.assertEqual(result['merge_readiness']['state'], 'ELIGIBLE')
        self.assertEqual(result['merge_readiness']['executor']['state'], 'UNSUPPORTED')
        self.assertEqual(result['approval_classification']['state'], 'unknown')

    def test_expired_and_future_are_never_current(self):
        self.assertEqual(module.readiness_reports(reports(), NOW + timedelta(minutes=16)), {})
        self.assertEqual(module.readiness_reports(reports(), NOW - timedelta(seconds=1)), {})

    def test_last_good_fallback_strips_reports_and_old_color(self):
        row=reports();row['approval_presentation']={'head_sha':'a'*40,'review_decision':'APPROVED','state':'clean','summary':'Old claim.'}
        snapshot={'status':'unavailable','stale':True,'truncated':False,'items':[row]}
        result=module.current_recent_merges(snapshot,NOW)
        self.assertNotIn('merge_readiness',result['items'][0])
        self.assertNotIn('approval_classification',result['items'][0])
        self.assertNotIn('approval_presentation',result['items'][0])
        snapshot.update(status='ok',stale=False)
        result=module.current_recent_merges(snapshot,NOW+timedelta(minutes=16))
        self.assertNotIn('merge_readiness',result['items'][0])
        self.assertIn('merge_readiness',row,'Expiry does not mutate last-good data')

    def test_known_classification_needs_original_evidence_binding(self):
        row = reports(); row['approval_classification']['state'] = 'clean'
        with self.assertRaises(ValueError): module.readiness_reports(row, NOW)
        row['approval_classification']['evidence_sha256'] = 'f' * 64
        self.assertEqual(module.readiness_reports(row, NOW)['approval_classification']['state'], 'clean')

    def test_invalid_identity_and_incomplete_eligible_rejected(self):
        changes = [lambda r: r.update(head_sha='b' * 40),
            lambda r: r['merge_readiness'].update(policy_sha256=None),
            lambda r: r['merge_readiness'].update(qualifying_approvals=0),
            lambda r: r['merge_readiness'].update(conversation_required=True, unresolved=1),
            lambda r: r['merge_readiness'].update(conversation_required=None),
            lambda r: r['merge_readiness'].update(base_ref='../escape'),
            lambda r: r['merge_readiness'].update(expires_at=(NOW+timedelta(hours=1)).isoformat()),
            lambda r: r['merge_readiness'].update(reasons=[]),
            lambda r: r['merge_readiness'].update(state='APPROVED'),
            lambda r: r['approval_classification'].update(review_ids=[8,8]),
            lambda r: r['approval_classification'].update(state='clean',review_ids=[])]
        for change in changes:
            row=reports();change(row)
            with self.subTest(row=row), self.assertRaises(ValueError): module.readiness_reports(row,NOW)

    def test_unknown_and_unsupported_need_no_manufactured_evidence(self):
        row=reports()
        for state in ('UNKNOWN','UNSUPPORTED','BLOCKED'):
            row['merge_readiness'].update(state=state,base_sha=None,base_ref=None,policy_sha256=None,
                evidence_sha256=None,required_approvals=None,qualifying_approvals=None,conversation_required=None,unresolved=None)
            self.assertEqual(module.readiness_reports(row,NOW)['merge_readiness']['state'],state)


if __name__ == '__main__': unittest.main()
