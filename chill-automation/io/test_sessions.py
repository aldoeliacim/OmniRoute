"""B1 replay: unknown Sessions must not enter the idle cleanup path."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import test_io as core

gate = core.gate

# Same accepted structural contract as monitor/payloads/chill_health_probe.py.
INVALID_SESSIONS = [
    {}, '', {'Items': []}, 'sessions', None, False, 0,
    [{}], [None], [''], [[]], [False],
] + [
    [{'Id': 'idle', 'NowPlayingItem': value}]
    for value in ('', 'item', [], ['item'], False, 0)
] + [
    [{'Id': 'idle', 'PlayState': value}]
    for value in (None, '', [], False, 0)
] + [
    [{'NowPlayingItem': {'Id': 'item'}, 'PlayState': value}]
    for value in (None, '', [], False, 0)
] + [
    [{'Id': 'idle', 'PlayState': {'IsPaused': value}}]
    for value in (None, '', 'true', 'false', 0, 1, [], {})
] + [
    [{'NowPlayingItem': {'Id': 'item'}, 'PlayState': {'IsPaused': value}}]
    for value in (None, '', 'true', 'false', 0, 1, [], {})
]
IDLE_SESSIONS = [
    [], [{'Id': 'idle'}], [{'Id': 'idle', 'PlayState': {}}],
    [{'NowPlayingItem': None}], [{'NowPlayingItem': {}}],
    [{'Id': 'idle', 'NowPlayingItem': None, 'PlayState': {'IsPaused': False}}],
    [{'NowPlayingItem': {'Id': 'item'}, 'PlayState': {'IsPaused': True}}],
    [{'Id': 'idle'}, {'NowPlayingItem': {'Id': 'item'}, 'PlayState': {'IsPaused': True}}],
]
ACTIVE = {'NowPlayingItem': {'Id': 'item'}, 'PlayState': {'IsPaused': False}}


class SessionSchemaTests(unittest.TestCase):
    def test_invalid_sessions_raise_instead_of_reporting_idle(self):
        for payload in INVALID_SESSIONS:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    gate.active_sessions(payload)

    def test_all_rows_validated_even_after_active_playback(self):
        for payload in INVALID_SESSIONS:
            if isinstance(payload, list):
                with self.subTest(payload=payload):
                    with self.assertRaises(ValueError):
                        gate.active_sessions([ACTIVE] + payload)

    def test_valid_idle_and_explicitly_paused_sessions_are_idle(self):
        for payload in IDLE_SESSIONS:
            with self.subTest(payload=payload):
                self.assertIs(gate.active_sessions(payload), False)

    def test_missing_pause_flag_remains_busy_and_active_row_wins(self):
        for row in (ACTIVE, {'NowPlayingItem': {'Id': 'item'}},
                    {'NowPlayingItem': {'Id': 'item'}, 'PlayState': {}}):
            for idle in IDLE_SESSIONS:
                with self.subTest(row=row, idle=idle):
                    self.assertIs(gate.active_sessions(idle + [row]), True)
                    self.assertIs(gate.active_sessions([row] + idle), True)


class SessionFrameReplayTests(unittest.TestCase):
    setUp = core.OwnershipTests.setUp
    controller = core.OwnershipTests.controller

    def busy_from_main(self, payload=None, error=None):
        # Exercise main's real busy() wrapper, not a copy of its exception policy.
        # Dry-run only: fixture key/client/processes, no live API or signals.
        with patch.object(gate, 'HTTP') as http, \
             patch.object(gate, 'Processes', return_value=self.proc), \
             patch.object(gate.Path, 'read_text', return_value='fixture-key'), \
             patch.object(gate.sys, 'argv', ['chill_io_gate.py', '--once',
                                           '--jellyfin-key-file', '/fixture/key']), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            http.return_value.get.return_value = payload
            http.return_value.get.side_effect = error
            self.assertEqual(gate.main(), 0)
            http.return_value.get.assert_called_once_with('Sessions')
            return json.loads(output.getvalue())['busy']

    def protected_controller(self, manual_limit=False):
        self.qbt.limits = dict(download=0, upload=1000000 if manual_limit else 0)
        self.proc.rows[3] = dict(self.proc.rows[2], pid=3, start=102, digest='manual', state='T')
        self.qbt.torrents = [
            dict(hash='a'*40, added_on=123, state='checkingDL', tags=''),
            dict(hash='b'*40, added_on=124, state='stoppedDL', tags=''),
        ]
        c = self.controller()
        c.pause_all()
        c.qbt_tick(True)
        self.proc.calls.clear()
        self.qbt.calls.clear()
        return c

    def assert_protected(self, c, manual_limit=False):
        self.assertEqual(self.qbt.limits,
                         dict(download=gate.CAP, upload=1000000 if manual_limit else gate.CAP))
        self.assertEqual(set(c.state['processes']), {'1', '2'})
        self.assertEqual([p['state'] for p in self.proc.rows.values()], ['T', 'T', 'T'])
        self.assertEqual(self.qbt.torrents[0]['state'], 'stoppedDL')
        self.assertIn('a'*40, c.state['torrents'])
        self.assertFalse(any(e == 'torrents/start' for e, _ in self.qbt.calls))
        self.assertNotIn((3, gate.signal.SIGCONT), self.proc.calls)

    def test_replay_b1_malformed_sessions_retain_caps_and_owned_stops(self):
        c = self.protected_controller()
        for payload in INVALID_SESSIONS:
            with self.subTest(payload=payload):
                c.frame(self.busy_from_main(payload), lambda _: False)
                self.assert_protected(c)

    def test_valid_idle_releases_only_owned_caps_and_stops(self):
        for payload in IDLE_SESSIONS:
            with self.subTest(payload=payload):
                c = self.protected_controller()
                c.frame(self.busy_from_main(payload), lambda _: False)
                self.assertEqual(self.qbt.limits, dict(download=0, upload=0))
                self.assertEqual([p['state'] for p in self.proc.rows.values()], ['S', 'S', 'T'])
                self.assertEqual([t['state'] for t in self.qbt.torrents], ['checkingDL', 'stoppedDL'])
                self.assertFalse(any(c.state[k] for k in ('limits', 'processes', 'torrents')))
                self.assertNotIn((3, gate.signal.SIGCONT), self.proc.calls)

    def test_unknown_then_idle_preserves_lower_manual_cap_and_manual_stops(self):
        c = self.protected_controller(manual_limit=True)
        c.frame(self.busy_from_main({}), lambda _: False)
        self.assert_protected(c, manual_limit=True)
        c.frame(self.busy_from_main([]), lambda _: False)
        self.assertEqual(self.qbt.limits, dict(download=0, upload=1000000))
        self.assertEqual(self.proc.rows[3]['state'], 'T')
        self.assertEqual(self.qbt.torrents[1]['state'], 'stoppedDL')

    def test_transport_error_still_retains_busy_protections(self):
        c = self.protected_controller()
        c.frame(self.busy_from_main(error=OSError('fixture outage')), lambda _: False)
        self.assert_protected(c)


if __name__ == '__main__':
    unittest.main(verbosity=2)
