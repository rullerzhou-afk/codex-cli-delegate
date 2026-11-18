"""Read-only PID-reuse recovery regressions; no real processes or model calls."""
import copy
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SKILL = Path(os.environ.get('DELEGATE_SKILL_UNDER_TEST', str(Path(__file__).resolve().parents[1])))
sys.path.insert(0, str(SKILL / 'scripts'))
import claude_task as ct
import delegate_process as dp
candidate = Path(os.environ.get('DELEGATE_RECOVERY_UNDER_TEST', str(SKILL / 'scripts/delegate_recovery.py')))
spec = importlib.util.spec_from_file_location('tested_delegate_recovery', candidate)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)

class HistoricalPIDReuse(unittest.TestCase):
    def setUp(self):
        self.identity = {'pid': 3008, 'run_token': 'codexdel-old-unique',
                         'lstart': 'Tue Sep 15 19:37:45 2026', 'identity_verified': True}
        self.old = {'round': 0, 'finalized': True, 'exit_code': 0,
                    'finished_at': '2026-09-15T11:42:17Z', 'worker': self.identity}
        self.current = {'round': 1, 'finalized': True, 'exit_code': 0}
        self.job = {'current_round': 1, 'rounds': [self.old, self.current], 'transport': 'cli'}
        self.probe = {'lstart': 'Thu Sep 24 12:23:43 2026', 'command': '/system/unrelated'}

    def blockers(self, probe=None, state='mismatch'):
        def classify(record):
            return state if record else 'unknown'
        with patch.object(ct, 'identity_state', side_effect=classify), \
             patch.object(dp, 'ps_probe', return_value=self.probe if probe is None else probe), \
             patch.object(dp, '_signal_run', side_effect=AssertionError('must not signal')):
            return recovery.live_blockers(self.job)

    def test_finished_historical_reused_pid_no_longer_blocks_and_history_unchanged(self):
        original = copy.deepcopy(self.job)
        self.assertEqual(self.blockers(), [])
        self.assertEqual(self.job, original)

    def test_same_birth_command_mismatch_still_blocks(self):
        self.assertEqual(len(self.blockers({**self.probe, 'lstart': self.identity['lstart']})), 1)

    def test_old_token_or_earlier_birth_still_blocks(self):
        for p in [{**self.probe, 'command': self.identity['run_token']},
                  {**self.probe, 'lstart': 'Mon Sep 14 12:23:43 2026'}]:
            with self.subTest(p=p): self.assertEqual(len(self.blockers(p)), 1)

    def test_incomplete_or_unverified_history_still_blocks(self):
        original = copy.deepcopy(self.old)
        for key, value in [('finalized', False), ('exit_code', None), ('exit_code', False),
                           ('finished_at', None), ('claude_launch_pending', True), ('round', '0')]:
            with self.subTest(key=key, value=value):
                self.old.clear(); self.old.update(copy.deepcopy(original)); self.old[key] = value
                self.assertEqual(len(self.blockers()), 1)

    def test_current_round_is_never_exempted(self):
        self.current['worker'] = copy.deepcopy(self.identity)
        self.current['finished_at'] = self.old['finished_at']
        result = self.blockers()
        self.assertEqual([r['round'] for r in result], [1])

    def test_missing_or_kernel_identity_still_blocks(self):
        original = copy.deepcopy(self.identity)
        for key, value in [('identity_verified', False), ('lstart', None), ('run_token', ''),
                           ('identity_method', 'darwin_proc'), ('pid', True)]:
            with self.subTest(key=key):
                self.identity.clear(); self.identity.update(original); self.identity[key] = value
                self.assertEqual(len(self.blockers()), 1)

    def test_probe_failure_race_and_invalid_date_still_block(self):
        for probes in [[None, None], [self.probe, {**self.probe, 'command': 'changed'}],
                       [{'lstart': 'invalid', 'command': 'other'}] * 2,
                       [{'lstart': self.probe['lstart']}] * 2]:
            with self.subTest(probes=probes), patch.object(dp, 'ps_probe', side_effect=probes):
                self.assertFalse(recovery._finished_historical_pid_reused(self.old, self.identity, 1))

    def test_alive_and_unverifiable_remain_blockers_exited_does_not(self):
        for state in ['alive', 'unverifiable']:
            with self.subTest(state=state): self.assertEqual(len(self.blockers(state=state)), 1)
        self.assertEqual(self.blockers(state='exited'), [])

    def test_stop_classification_and_signalling_are_unchanged(self):
        with patch.object(dp, 'pid_liveness', return_value='present'), \
             patch.object(dp, 'ps_probe', return_value=self.probe), \
             patch.object(dp, '_signal_run') as signal:
            self.assertEqual(dp.identity_state(self.identity), 'mismatch')
            outcome = dp.terminate_recorded(self.identity)
            self.assertFalse(outcome['signalled']); self.assertTrue(outcome['refused'])
            signal.assert_not_called()
        self.assertNotIn('mismatch', dp.STATE_GONE)



class DarwinHistoricalPIDReuse(unittest.TestCase):
    def setUp(self):
        import calendar
        from datetime import datetime
        def micros(value):
            return calendar.timegm(datetime.strptime(value, '%Y-%m-%d %H:%M:%S').timetuple()) * 1000000
        self.birth = micros('2026-09-27 05:38:15') + 505538
        self.finish = micros('2026-09-27 05:42:37')
        self.identity = {'pid': 47410, 'run_token': 'codexdel-test-history',
                         'identity_method': 'darwin_proc', 'identity_verified': True,
                         'kernel': {'birth_us': self.birth, 'uid': 501, 'pgid': 47410,
                                    'executable': '/test/opencode'}}
        self.old = {'round': 0, 'finalized': True, 'exit_code': 0,
                    'finished_at': '2026-09-27T05:42:37Z', 'claude': self.identity}
        self.current = {'round': 1, 'finalized': True, 'exit_code': 0}
        self.job = {'current_round': 1, 'rounds': [self.old, self.current], 'transport': 'cli'}
        self.probe = {'birth_us': micros('2026-09-27 10:38:06'),
                      'command': '/usr/sbin/unrelated-system-service'}

    def blockers(self, state='unverifiable', probes=None):
        before = copy.deepcopy(self.job)
        with patch.object(ct, 'identity_state', side_effect=lambda r: state if r else 'unknown'), \
             patch.object(recovery, '_historical_ps_probe_utc', side_effect=probes or [self.probe] * 2), \
             patch.object(dp, '_signal_run') as signal:
            result = recovery.live_blockers(self.job)
            signal.assert_not_called()
        self.assertEqual(self.job, before)
        return result

    def test_finished_darwin_with_unreadable_kernel_replaced_pid_clears(self):
        self.assertEqual(self.blockers(), [])
        self.assertEqual(self.blockers(state='mismatch'), [])

    def test_current_round_does_not_use_fallback(self):
        self.old['round'] = 1
        with patch.object(recovery, '_historical_ps_probe_utc') as probe:
            self.assertFalse(recovery._finished_historical_pid_reused(self.old, self.identity, 1))
            probe.assert_not_called()
        self.assertEqual(len(self.blockers()), 1)

    def test_alive_process_never_uses_historical_exemption(self):
        with patch.object(ct, 'identity_state', side_effect=lambda r: 'alive' if r else 'unknown'), \
             patch.object(recovery, '_historical_ps_probe_utc') as probe:
            self.assertEqual(len(recovery.live_blockers(self.job)), 1)
            probe.assert_not_called()

    def test_unfinished_and_malformed_records_remain_blocked(self):
        original = copy.deepcopy(self.old)
        for key, value in [('finalized', False), ('exit_code', None), ('exit_code', True),
                           ('claude_launch_pending', True), ('finished_at', None),
                           ('finished_at', 'invalid'), ('finished_at', '2026-09-27T05:42:37'),
                           ('finished_at', '2026-09-27T05:38:15Z')]:
            with self.subTest(key=key, value=value):
                self.old.clear(); self.old.update(copy.deepcopy(original)); self.old[key] = value
                self.assertEqual(len(self.blockers()), 1)

    def test_missing_birth_unverified_unknown_method_and_token_block(self):
        original = copy.deepcopy(self.identity)
        for key, value in [('kernel', None), ('kernel', {}), ('kernel', {'birth_us': True}),
                           ('kernel', {'birth_us': -1}), ('kernel', {'birth_us': str(self.birth)}),
                           ('identity_verified', False), ('run_token', ''), ('pid', True),
                           ('identity_method', 'unknown')]:
            with self.subTest(key=key, value=value):
                self.identity.clear(); self.identity.update(copy.deepcopy(original)); self.identity[key] = value
                self.assertEqual(len(self.blockers()), 1)

    def test_same_second_same_birth_earlier_and_before_finish_block(self):
        for birth in [self.birth - 505538, self.birth, self.birth + 1, self.finish - 1, self.finish]:
            with self.subTest(birth=birth):
                self.assertEqual(len(self.blockers(probes=[{**self.probe, 'birth_us': birth}] * 2)), 1)

    def test_failed_unstable_or_old_token_probes_remain_blocked(self):
        for probes in [[None, None], [self.probe, None],
                       [self.probe, {**self.probe, 'birth_us': self.probe['birth_us'] + 1000000}],
                       [self.probe, {**self.probe, 'command': 'changed'}],
                       [{**self.probe, 'command': self.identity['run_token']}] * 2]:
            with self.subTest(probes=probes): self.assertEqual(len(self.blockers(probes=probes)), 1)

    def test_explicit_finish_offset_is_compared_as_absolute_time(self):
        self.old['finished_at'] = '2026-09-27T13:42:37+08:00'
        self.assertEqual(self.blockers(), [])
        self.old['finished_at'] = '2026-09-27T19:00:00+08:00'
        self.assertEqual(len(self.blockers()), 1)

    def test_stop_stays_unverifiable_and_never_signals(self):
        import kimi_backend
        with patch.object(dp, 'pid_liveness', return_value='present'), \
             patch.object(kimi_backend, 'kernel_identity', return_value=None), \
             patch.object(dp, '_signal_run') as signal:
            self.assertEqual(dp.identity_state(self.identity), 'unverifiable')
            stopped = dp.terminate_recorded(self.identity)
            self.assertFalse(stopped['signalled']); self.assertTrue(stopped['refused'])
            signal.assert_not_called()
        self.assertNotIn('unverifiable', dp.STATE_GONE)


class HistoricalUTCProbe(unittest.TestCase):
    def probe(self, stdout=b'47410 Sun Sep 27 10:38:06 2026 /usr/sbin/test service\n', rc=0):
        import subprocess
        result = subprocess.CompletedProcess([], rc, stdout=stdout)
        with patch.object(subprocess, 'run', return_value=result) as run:
            answer = recovery._historical_ps_probe_utc(47410)
        call = run.call_args
        self.assertEqual(call.kwargs['env']['TZ'], 'UTC0')
        self.assertEqual(call.kwargs['env']['LC_ALL'], 'C')
        self.assertEqual(call.args[0][-1], 'pid=,lstart=,command=')
        self.assertEqual(call.kwargs['timeout'], 5)
        return answer

    def test_atomic_fields_and_utc_birth(self):
        result = self.probe()
        self.assertEqual(result, {'birth_us': 1790505486000000, 'command': '/usr/sbin/test service'})

    def test_missing_wrong_pid_invalid_date_and_nonzero_return_fail_closed(self):
        for output in [b'', b'47411 Sun Sep 27 10:38:06 2026 /system',
                       b'47410 Bad Bad 27 10:38:06 2026 /system',
                       b'47410 Sun Sep 27 10:38:06 2026', b'\xff']:
            with self.subTest(output=output): self.assertIsNone(self.probe(output))
        self.assertIsNone(self.probe(rc=1))

    def test_timeout_and_os_error_fail_closed(self):
        import subprocess
        for error in [OSError('denied'), subprocess.TimeoutExpired('ps', 5)]:
            with self.subTest(error=error), patch.object(subprocess, 'run', side_effect=error):
                self.assertIsNone(recovery._historical_ps_probe_utc(47410))


if __name__ == '__main__': unittest.main()
