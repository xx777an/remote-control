import unittest
from uuid import uuid4
from input_gate import FixtureGate


class FixtureGateTests(unittest.TestCase):
    def setUp(self):
        self.peer = uuid4()
        self.other = uuid4()
        self.events = []
        self.now = 100
        self.gate = FixtureGate(self.peer, self.events.append, clock=lambda: self.now)

    def test_default_protected_and_wrong_peer_refused(self):
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.gate.arm(self.peer, 'default')
        self.assertFalse(self.gate.apply(self.other, 'default', 1, 'fixture:click'))
        for state in ('locked', 'prelogin', 'unknown'):
            self.assertFalse(self.gate.apply(self.peer, state, 1, 'fixture:click'))
        self.assertEqual(self.events, [])

    def test_accepts_only_fixed_fixture_actions_in_order(self):
        self.gate.arm(self.peer, 'default')
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'keyboard:any'))
        self.assertFalse(self.gate.apply(self.peer, 'default', 2, 'fixture:click'))
        self.assertTrue(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.assertTrue(self.gate.apply(self.peer, 'default', 2, 'fixture:key-test'))
        self.assertEqual(self.events, ['fixture:click', 'fixture:key-test'])

    def test_expiry_revocation_and_state_change_close_grant(self):
        self.gate.arm(self.peer, 'default')
        self.now += 15
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.assertFalse(self.gate.arm(self.peer, 'default'))
        self.setUp()
        self.assertTrue(self.gate.arm(self.peer, 'default'))
        self.gate.revoke()
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.assertFalse(self.gate.arm(self.peer, 'default'))
        self.setUp()
        self.assertTrue(self.gate.arm(self.peer, 'default'))
        self.assertFalse(self.gate.apply(self.peer, 'locked', 1, 'fixture:click'))
        self.assertFalse(self.gate.apply(self.peer, 'default', 1, 'fixture:click'))
        self.assertEqual(self.events, [])
