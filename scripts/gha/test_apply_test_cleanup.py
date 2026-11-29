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
