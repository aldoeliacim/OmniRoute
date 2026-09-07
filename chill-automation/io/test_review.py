import unittest
from unittest.mock import patch
import test_io as core

gate = core.gate


class ExplicitScopeReview(unittest.TestCase):
    def test_broad_or_noncanonical_cgroups_cannot_select_processes(self):
        for prefix, cgroup in [('/system.slice','/system.slice/arbitrary.service'),
                               ('/user.slice','/user.slice/user-1000.slice/session-1.scope'),
                               ('/system.slice/','/system.slice/arbitrary.service'),
                               ('/system.slice/../system.slice','/system.slice/../system.slice/a.service')]:
            with self.subTest(prefix=prefix):
                p = dict(exe='/nix/store/pkg/bin/ffmpeg', cgroup=cgroup, cmd=['ffmpeg'])
                self.assertFalse(gate.is_batch(p, [prefix]))

    def test_named_dedicated_batch_slice_is_supported(self):
        p = dict(exe='/nix/store/pkg/bin/.ffmpeg-wrapped',
                 cgroup='/chill-batch.slice/encode.service', cmd=['ffmpeg'])
        self.assertTrue(gate.is_batch(p, ['/chill-batch.slice']))

    def test_missing_pidfd_support_fails_before_proc_discovery(self):
        with patch.object(gate.os, 'pidfd_open', None), \
             patch.object(gate.Path, 'read_text', side_effect=AssertionError('must fail before discovery')):
            with self.assertRaisesRegex(RuntimeError, 'pidfd'):
                gate.Processes([])
