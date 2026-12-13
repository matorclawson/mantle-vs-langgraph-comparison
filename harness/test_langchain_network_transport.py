import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from langchain_network_transport import collect_chain, experimental_same_group_watchdog
from langchain_sandbox_launch import (
    OUTPUT_LIMIT, ProbeResult, SANDBOX_EXEC, _keeper_exit, _keeper_ready, _keeper_record,
)
from test_langchain_sandbox_evidence import complete


def result():
    rows = [r for r in complete() if r['interpreter'] == '/eval/python']
    lines = [json.dumps([r for r in rows if r['depth'] == depth]).encode() + b'\n'
             for depth in range(3)]
    return ProbeResult(0, b''.join(lines), b'', False, False)


class NetworkTransportTests(unittest.TestCase):
    def test_watchdog_rejects_malformed_exit_after_release(self):
        for status, error in ((b'{"returncode":1,"returncode":0}\n', ValueError),
                              (b'{"returncode":false}\n', RuntimeError)):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                fake = Path(directory) / 'fake_keeper.py'
                fake.write_text(
                    'import os, sys\n'
                    'status, control, witness = int(sys.argv[1]), int(sys.argv[3]), int(sys.argv[7])\n'
                    'os.write(status, b"{\\"state\\":\\"ready\\",\\"version\\":1}\\n")\n'
                    'if os.read(control, 32) == b"RELEASE\\n": os.write(witness, b"R")\n'
                    f'os.write(status, {status!r})\n'
                    # Match the keeper's post-status anchor: do not exit before
                    # the owner has attempted same-group cleanup.
                    'os.read(control, 1)\n'
                )
                read_fd, write_fd = os.pipe()
                try:
                    with patch('langchain_sandbox_launch.Path') as keeper_path:
                        keeper_path.return_value.with_name.return_value = fake
                        with self.assertRaises(error):
                            experimental_same_group_watchdog(
                                [sys.executable, '-c', 'pass'], env={},
                                pass_fds=(write_fd,), timeout=5)
                    os.close(write_fd)
                    write_fd = -1
                    self.assertTrue(select.select([read_fd], [], [], 2)[0])
                    self.assertEqual(os.read(read_fd, 16), b'R')
                    self.assertTrue(select.select([read_fd], [], [], 2)[0])
                    self.assertEqual(os.read(read_fd, 1), b'')
                finally:
                    os.close(read_fd)
                    if write_fd >= 0:
                        os.close(write_fd)

    def test_group_signal_failure_cannot_report_success(self):
        # The real signal first ensures this fixture does not leak; the injected
        # error tests propagation only, not a real kernel EPERM or containment.
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'fake_keeper.py'
            fake.write_text(
                'import os, sys\n'
                'status, control = int(sys.argv[1]), int(sys.argv[3])\n'
                'os.write(status, b"{\\"state\\":\\"ready\\",\\"version\\":1}\\n")\n'
                'os.read(control, 32)\n'
                'os.write(status, b"{\\"returncode\\":0}\\n")\n'
                'os.close(status)\n'
                'os.close(1); os.close(2)\n'
                'os.read(control, 1)\n'
            )
            real_killpg = os.killpg
            calls = []
            def signal_then_fail(pid, sig):
                calls.append((pid, sig))
                real_killpg(pid, sig)
                raise PermissionError(1, 'injected group signal failure')
            with patch('langchain_sandbox_launch.Path') as keeper_path:
                keeper_path.return_value.with_name.return_value = fake
                with patch('langchain_sandbox_launch.os.killpg', side_effect=signal_then_fail):
                    with self.assertRaisesRegex(PermissionError, 'injected group signal failure'):
                        experimental_same_group_watchdog(
                            [sys.executable, '-c', 'pass'], env={}, pass_fds=(), timeout=5)
            self.assertEqual(len(calls), 1)

    def test_watchdog_never_releases_on_malformed_readiness(self):
        for status, error in ((b'{"state":"wrong","state":"ready","version":1}\n', ValueError),
                              (b'{"state":"ready","version":true}\n', RuntimeError)):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                fake = Path(directory) / 'fake_keeper.py'
                fake.write_text(
                    'import os, sys\n'
                    'status, control, witness = int(sys.argv[1]), int(sys.argv[3]), int(sys.argv[7])\n'
                    'os.write(witness, b"R")\n'
                    f'os.write(status, {status!r})\n'
                    'if os.read(control, 32): os.write(witness, b"X")\n'
                )
                read_fd, write_fd = os.pipe()
                try:
                    with patch('langchain_sandbox_launch.Path') as keeper_path:
                        keeper_path.return_value.with_name.return_value = fake
                        with self.assertRaises(error):
                            experimental_same_group_watchdog(
                                [sys.executable, '-c', 'pass'], env={},
                                pass_fds=(write_fd,), timeout=5)
                    os.close(write_fd)
                    write_fd = -1
                    self.assertTrue(select.select([read_fd], [], [], 2)[0])
                    self.assertEqual(os.read(read_fd, 16), b'R')
                    self.assertTrue(select.select([read_fd], [], [], 2)[0])
                    self.assertEqual(os.read(read_fd, 1), b'')
                finally:
                    os.close(read_fd)
                    if write_fd >= 0:
                        os.close(write_fd)

    def test_keeper_status_requires_exact_protocol_types(self):
        _keeper_ready({'state': 'ready', 'version': 1})
        self.assertEqual(_keeper_exit({'returncode': 0}), 0)
        for version in (True, 1.0, '1', None):
            with self.subTest(version=version), self.assertRaises(RuntimeError):
                _keeper_ready({'state': 'ready', 'version': version})
        for record in ({'returncode': False}, {'returncode': 0.0},
                       {'returncode': 0, 'exec_failed': False},
                       {'returncode': 127, 'exec_failed': True}):
            with self.subTest(record=record), self.assertRaises(RuntimeError):
                _keeper_exit(record)

    def test_keeper_status_rejects_ambiguous_or_nonobject_json(self):
        self.assertEqual(_keeper_record(b'{"returncode":0}'), {'returncode': 0})
        for record in (b'{"returncode":1,"returncode":0}',
                       b'{"state":"bad","state":"ready","version":1}',
                       b'[]', b'null', b'{'):
            with self.subTest(record=record), self.assertRaises(ValueError):
                _keeper_record(record)

    def test_closed_output_does_not_turn_hung_service_into_success(self):
        read_fd, write_fd = os.pipe()
        try:
            program = (f'import os, time; os.write({write_fd}, b"ready\\n"); '
                       'os.close(1); os.close(2); time.sleep(30)')
            with self.assertRaises(subprocess.TimeoutExpired):
                experimental_same_group_watchdog(
                    [sys.executable, '-c', program], env={}, pass_fds=(write_fd,), timeout=3)
            os.close(write_fd)
            write_fd = -1
            self.assertTrue(select.select([read_fd], [], [], 2)[0])
            self.assertEqual(os.read(read_fd, 16), b'ready\n')
            self.assertTrue(select.select([read_fd], [], [], 2)[0])
            self.assertEqual(os.read(read_fd, 1), b'')
        finally:
            os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)

    def test_watchdog_bounds_cancellation_resistant_async_cleanup(self):
        read_fd, write_fd = os.pipe()
        program = f'''import asyncio, os
async def cleanup():
    try:
        os.write({write_fd}, b"started\\n")
        await asyncio.Event().wait()
    except asyncio.CancelledError:
        os.write({write_fd}, b"cancelled\\n")
        await asyncio.Event().wait()
async def main():
    await asyncio.wait_for(cleanup(), timeout=0.1)
asyncio.run(main())
'''
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                experimental_same_group_watchdog(
                    [sys.executable, '-c', program], env={}, pass_fds=(write_fd,), timeout=3)
            os.close(write_fd)
            write_fd = -1
            self.assertTrue(select.select([read_fd], [], [], 2)[0])
            self.assertEqual(os.read(read_fd, 128), b'started\ncancelled\n')
            self.assertTrue(select.select([read_fd], [], [], 2)[0])
            self.assertEqual(os.read(read_fd, 1), b'')
        finally:
            os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)

    def test_closed_witness_does_not_mean_service_exited(self):
        read_fd, write_fd = os.pipe()
        closed = threading.Event()
        observed = []

        def observe():
            if select.select([read_fd], [], [], 5)[0]:
                observed.append(os.read(read_fd, 16))
                os.close(write_fd)
                if select.select([read_fd], [], [], 5)[0]:
                    observed.append(os.read(read_fd, 1))
                    closed.set()

        observer = threading.Thread(target=observe)
        observer.start()
        try:
            program = (f'import os, time; os.write({write_fd}, b"ready\\n"); '
                       f'os.close({write_fd}); time.sleep(30)')
            with self.assertRaises(subprocess.TimeoutExpired):
                experimental_same_group_watchdog(
                    [sys.executable, '-c', program], env={}, pass_fds=(write_fd,), timeout=3)
            self.assertTrue(closed.is_set(), 'witness closure was not observed before timeout')
            self.assertEqual(observed, [b'ready\n', b''])
        finally:
            observer.join(timeout=6)
            os.close(read_fd)
            if not observed:
                os.close(write_fd)

    def test_timeout_closes_witness_for_signal_resistant_owned_service(self):
        read_fd, write_fd = os.pipe()
        try:
            program = (
                'import os, signal, time; '
                'signal.signal(signal.SIGTERM, signal.SIG_IGN); '
                f'os.write({write_fd}, b"ready\\n"); '
                'time.sleep(30)'
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                experimental_same_group_watchdog(
                    [sys.executable, '-c', program], env={}, pass_fds=(write_fd,), timeout=2)
            os.close(write_fd)
            write_fd = -1
            self.assertTrue(select.select([read_fd], [], [], 2)[0], 'witness did not become readable')
            self.assertEqual(os.read(read_fd, 64), b'ready\n')
            self.assertTrue(select.select([read_fd], [], [], 2)[0], 'witness did not close')
            self.assertEqual(os.read(read_fd, 1), b'')
        finally:
            os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)

    def test_experimental_watchdog_bounds_blocked_fixture_and_output(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            experimental_same_group_watchdog([sys.executable, '-c', 'import time; time.sleep(30)'],
                                             env={}, pass_fds=(), timeout=0.5)
        bounded = experimental_same_group_watchdog(
            [sys.executable, '-c', 'import os; os.write(1,b"x"*70000)'],
            env={}, pass_fds=(), timeout=5)
        self.assertEqual(bounded.returncode, 0)
        self.assertEqual(len(bounded.stdout), OUTPUT_LIMIT)
        self.assertTrue(bounded.stdout_truncated)

    def test_only_fixed_command_is_passed_to_external_transport(self):
        transport = Mock(return_value=result())
        response = collect_chain('/eval/python', 1234, b'x' * 32, env={'PATH': '/bin'},
                                 timeout=5, transport=transport)
        self.assertEqual(response, result())
        command = transport.call_args.args[0]
        self.assertEqual(command[:2], [SANDBOX_EXEC, '-p'])
        self.assertIn('localhost:1234', command[2])
        self.assertEqual(command[3:], ['/eval/python', '-I', '-B',
                         str(Path(__file__).with_name('langchain_network_chain.py').resolve()),
                         '0', '1234', (b'x' * 32).hex()])
        self.assertEqual(transport.call_args.kwargs, {'env': {'PATH': '/bin'}, 'pass_fds': (), 'timeout': 5})

    def test_transport_failure_and_invalid_inputs_are_refused(self):
        transport = Mock(return_value=ProbeResult(0, b'', b'', False, False))
        with self.assertRaises(ValueError):
            collect_chain('/eval/python', 1234, b'x' * 32, env={}, timeout=5, transport=transport)
        for args in (('relative', 1234, b'x' * 32, {}, 5),
                     ('/eval/python', 0, b'x' * 32, {}, 5),
                     ('/eval/python', 1234, b'x', {}, 5),
                     ('/eval/python', 1234, b'x' * 32, {'API_KEY': 'x'}, 5),
                     ('/eval/python', 1234, b'x' * 32, {}, float('nan'))):
            unused = Mock()
            with self.subTest(args=args), self.assertRaises(ValueError):
                collect_chain(*args[:3], env=args[3], timeout=args[4], transport=unused)
            unused.assert_not_called()
