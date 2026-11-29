import copy
import unittest
from unittest.mock import patch
from apply_test_cleanup import EIP, check_phase, deleted


def row(addr, kind, before, actions=None):
    return {'address': addr, 'type': kind, 'mode': 'managed', 'change': {'actions': actions or ['delete'], 'before': before, 'after': None}}


class TwoPhaseCleanupTests(unittest.TestCase):
    def setUp(self):
        self.other = 'module.network.aws_nat_gateway.this[0]'
        self.eip = {'id': 'eipalloc-1', 'allocation_id': 'eipalloc-1', 'association_id': 'eipassoc-1', 'network_interface': 'eni-1', 'private_ip': '10.0.0.1'}
        self.nat = {'id': 'nat-1'}
        self.original = {EIP: ('aws_eip', self.eip), self.other: ('aws_nat_gateway', self.nat)}
        self.scope = patch('apply_test_cleanup.EXPECTED', frozenset(self.original))
        self.scope.start()
        self.addCleanup(self.scope.stop)

    def test_phase_one_exact_and_unchanged(self):
        plan = {'resource_changes': [row(self.other, 'aws_nat_gateway', self.nat)]}
        self.assertEqual(check_phase(plan, self.original, 1), {self.other})
        for rows in ([], [row(EIP, 'aws_eip', self.eip)], [row(self.other, 'aws_nat_gateway', {'id': 'nat-2'})], [row(self.other, 'aws_nat_gateway', self.nat, ['update'])]):
            with self.assertRaises(ValueError):
                check_phase({'resource_changes': rows}, self.original, 1)

    def test_residual_eip_requires_same_identity_and_no_association(self):
        fresh = {**self.eip, 'association_id': '', 'network_interface': '', 'private_ip': ''}
        self.assertEqual(check_phase({'resource_changes': [row(EIP, 'aws_eip', fresh)]}, self.original, 2), {EIP})
        for before in (self.eip, {**fresh, 'allocation_id': 'eipalloc-2'}, {**fresh, 'tags': {'Environment': 'prod'}}):
            with self.assertRaises(ValueError):
                check_phase({'resource_changes': [row(EIP, 'aws_eip', before)]}, self.original, 2)

    def test_duplicate_and_import_rejected(self):
        r = row(self.other, 'aws_nat_gateway', self.nat)
        with self.assertRaises(ValueError):
            deleted({'resource_changes': [r, r]})
        r['change']['importing'] = {'id': 'x'}
        with self.assertRaises(ValueError):
            deleted({'resource_changes': [r]})


class RdsRefreshCleanupTests(unittest.TestCase):
    def setUp(self):
        self.db_address = 'module.database.aws_db_instance.this'
        self.before = {
            'id': 'db-1', 'arn': 'arn:aws:rds:eu-west-1:326553917564:db:cloud5-infra-test-postgres',
            'tags_all': {'Environment': 'test', 'Owner': 'drghassen'},
            'latest_restorable_time': '2026-11-29T17:58:21Z',
            'deletion_protection': False, 'skip_final_snapshot': True,
            'delete_automated_backups': True,
        }
        self.original = {EIP: ('aws_eip', {}), self.db_address: ('aws_db_instance', self.before)}
        self.scope = patch('apply_test_cleanup.EXPECTED', frozenset(self.original))
        self.scope.start()
        self.addCleanup(self.scope.stop)

    def test_rds_latest_restorable_time_can_refresh_without_mutating_inputs(self):
        fresh = {**self.before, 'latest_restorable_time': '2026-11-29T18:01:27Z'}
        plan = {'resource_changes': [row(self.db_address, 'aws_db_instance', fresh)]}
        saved_plan, saved_original = copy.deepcopy(plan), copy.deepcopy(self.original)
        self.assertEqual(check_phase(plan, self.original, 1), {self.db_address})
        self.assertEqual(plan, saved_plan)
        self.assertEqual(self.original, saved_original)

    def test_rds_other_attribute_changes_are_still_rejected(self):
        fresh = {**self.before, 'latest_restorable_time': '2026-11-29T18:01:27Z'}
        changes = {
            'id': 'db-2', 'arn': self.before['arn'] + '-other',
            'tags_all': {'Environment': 'prod', 'Owner': 'drghassen'},
            'deletion_protection': True, 'skip_final_snapshot': False,
            'delete_automated_backups': False, 'unexpected_attribute': 'new',
        }
        for key, value in changes.items():
            with self.subTest(attribute=key), self.assertRaisesRegex(ValueError, 'resource attributes changed'):
                check_phase({'resource_changes': [row(self.db_address, 'aws_db_instance', {**fresh, key: value})]}, self.original, 1)
        del fresh['id']
        with self.assertRaisesRegex(ValueError, 'resource attributes changed'):
            check_phase({'resource_changes': [row(self.db_address, 'aws_db_instance', fresh)]}, self.original, 1)

    def test_latest_restorable_time_is_not_ignored_for_other_types(self):
        fresh = {**self.before, 'latest_restorable_time': '2026-11-29T18:01:27Z'}
        for kind in ('aws_nat_gateway', 'aws_rds_cluster'):
            original = {**self.original, self.db_address: (kind, self.before)}
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'resource attributes changed'):
                check_phase({'resource_changes': [row(self.db_address, kind, fresh)]}, original, 1)

    def test_resource_type_change_is_still_rejected(self):
        plan = {'resource_changes': [row(self.db_address, 'aws_rds_cluster', self.before)]}
        with self.assertRaisesRegex(ValueError, 'resource type changed'):
            check_phase(plan, self.original, 1)
