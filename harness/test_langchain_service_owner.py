import signal
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_service_owner import read_ready_line, run_owned_services, write_startup
from test_adapter_mcp import FAKE


class OwnerTests(unittest.TestCase):
    def test_startup_write_times_out_on_full_pipe(self):
        read_fd, write_fd = os.pipe()
        try:
            os.set_blocking(write_fd, False)
            while True:
                try:
                    os.write(write_fd, b'x' * 4096)
                except BlockingIOError:
                    break
            with self.assertRaises(TimeoutError):
                write_startup(write_fd, b'x', time.monotonic() + 0.05)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_readiness_is_bounded_and_preserves_following_bytes(self):
        read_fd, write_fd = os.pipe()
        try:
            with self.assertRaises(TimeoutError):
                read_ready_line(read_fd, 0.05)
            os.write(write_fd, b'ready\nlater')
            self.assertEqual(read_ready_line(read_fd, 1), b'ready')
            self.assertEqual(os.read(read_fd, 5), b'later')
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_readiness_refuses_closed_or_oversized_line(self):
        read_fd, write_fd = os.pipe()
        try:
            os.close(write_fd)
            with self.assertRaises(RuntimeError):
                read_ready_line(read_fd, 1)
        finally:
            os.close(read_fd)
        read_fd, write_fd = os.pipe()
        try:
            os.write(write_fd, b'x' * 4097)
            with self.assertRaises(ValueError):
                read_ready_line(read_fd, 1)
        finally:
            os.close(read_fd)
            os.close(write_fd)
    def test_supervisor_kill_reaps_both_direct_services(self):
        command = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'import os,signal; os.kill(os.getpid(),signal.SIGKILL)']
        result, children, records = run_owned_services(supervisor, [command, command], env={}, timeout=5)
        self.assertEqual(result, -signal.SIGKILL)
        self.assertEqual(children, (-signal.SIGKILL, -signal.SIGKILL))
        self.assertEqual(records, ())

    def test_supervisor_timeout_reaps_direct_services(self):
        command = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'import time; time.sleep(30)']
        with self.assertRaises(subprocess.TimeoutExpired):
            run_owned_services(supervisor, [command, command], env={}, timeout=0.3)

    def test_readiness_timeout_prevents_supervisor_start(self):
        command = [sys.executable, '-c', 'import time; time.sleep(30)']
        with self.assertRaises(TimeoutError):
            run_owned_services(['/does/not/exist'], [command, command], env={}, timeout=0.2)

    def test_worker_json_readiness_and_binding_input(self):
        worker = [sys.executable, '-c',
                  'import json,sys,time; assert json.loads(sys.stdin.readline()) == {"fixture": 1}; '
                  'print(json.dumps({"state":"ready"}),flush=True); sys.stdin.read(); '
                  'print(json.dumps({"state":"stopped","usage":"x"*8000}),flush=True)']
        other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'pass']
        result, children, records = run_owned_services(supervisor, [other, worker], env={}, timeout=5,
            service_inputs=(None, b'{"fixture":1}\n'), service_protocols=('line', 'worker-json'))
        self.assertEqual(result, 0)
        self.assertEqual(children, (-signal.SIGKILL, 0))
        self.assertEqual(records, ({'state': 'stopped', 'usage': 'x' * 8000},))

    def test_worker_missing_shutdown_record_is_refused(self):
        worker = [sys.executable, '-c',
                  'import sys; sys.stdin.readline(); print("{\\"state\\":\\"ready\\"}",flush=True); '
                  'sys.stdin.read()']
        other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        with self.assertRaises(RuntimeError):
            run_owned_services([sys.executable, '-c', 'pass'], [other, worker], env={}, timeout=5,
                service_inputs=(None, b'{}\n'), service_protocols=('line', 'worker-json'))

    def test_receipt_retains_worker_record_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            receipt = Path(directory) / 'receipt.json'
            worker = [sys.executable, '-c', 'import sys; sys.stdin.readline(); '
                      'print("{\\"state\\":\\"ready\\"}",flush=True); sys.stdin.read(); '
                      'print("{\\"state\\":\\"stopped\\",\\"conversations\\":1}",flush=True)']
            other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
            run_owned_services([sys.executable, '-c', 'pass'], [other, worker], env={}, timeout=5,
                service_inputs=(None, b'{}\n'), service_protocols=('line', 'worker-json'),
                receipt_path=receipt)
            evidence = json.loads(receipt.read_text())
            self.assertEqual(evidence['worker_shutdown'], [{'state': 'stopped', 'conversations': 1}])
            self.assertEqual(evidence['supervisor_returncode'], 0)
            with self.assertRaises(FileExistsError):
                run_owned_services([], [other, worker], env={}, timeout=5, receipt_path=receipt)
            self.assertEqual(json.loads(receipt.read_text()), evidence)

    def test_receipt_stays_unknown_when_startup_fails(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            receipt = Path(directory) / 'receipt.json'
            with self.assertRaises(FileNotFoundError):
                run_owned_services([], [['/does/not/exist'], ['/does/not/exist']],
                                   env={}, timeout=5, receipt_path=receipt)
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})

    def test_signal_failure_does_not_skip_other_service_cleanup(self):
        command = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        real_killpg = os.killpg
        signaled = []
        def signal_then_fail_first(pid, sig):
            real_killpg(pid, sig)
            signaled.append(pid)
            if len(signaled) == 1:
                raise PermissionError('injected after signaling owned fixture')
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            receipt = Path(directory) / 'receipt.json'
            with patch('langchain_service_owner.os.killpg', side_effect=signal_then_fail_first):
                with self.assertRaisesRegex(RuntimeError, 'Service cleanup incomplete'):
                    run_owned_services([sys.executable, '-c', 'pass'], [command, command],
                                       env={}, timeout=5, receipt_path=receipt)
            self.assertEqual(len(signaled), 2)
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})

    def test_mcp_authenticated_readiness_with_reserved_listener(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            mcp = [sys.executable, '-c', FAKE, str(listener.fileno())]
            other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
            supervisor = [sys.executable, '-c', 'pass']
            result, children, _ = run_owned_services(supervisor, [mcp, other],
                env={'MCP_BANKING_TOKEN': 'x' * 32}, timeout=5,
                service_pass_fds=((listener.fileno(),), ()),
                service_protocols=('mcp-http', 'line'),
                mcp_readiness=(listener.getsockname()[1], 'x' * 32))
            self.assertEqual(result, 0)
            self.assertEqual(children, (-signal.SIGKILL, -signal.SIGKILL))

    def test_mcp_wrong_capability_is_refused(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            mcp = [sys.executable, '-c', FAKE, str(listener.fileno())]
            other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
            with self.assertRaisesRegex(RuntimeError, 'authentication'):
                run_owned_services(['/does/not/exist'], [mcp, other],
                    env={'MCP_BANKING_TOKEN': 'x' * 32}, timeout=5,
                    service_pass_fds=((listener.fileno(),), ()),
                    service_protocols=('mcp-http', 'line'),
                    mcp_readiness=(listener.getsockname()[1], 'y' * 32))

    def test_each_service_inherits_its_reserved_listener(self):
        with socket.socket() as first, socket.socket() as second:
            first.bind(('127.0.0.1', 0))
            second.bind(('127.0.0.1', 0))
            listeners = (first, second)
            argv = [[sys.executable, '-c',
                     'import socket,sys,time; s=socket.socket(fileno=int(sys.argv[1])); '
                     's.listen(); print("READY",flush=True); time.sleep(30)', str(sock.fileno())] for sock in listeners]
            supervisor = [sys.executable, '-c',
                          'import socket,sys; [socket.create_connection(("127.0.0.1",int(p))).close() for p in sys.argv[1:]]',
                          *(str(sock.getsockname()[1]) for sock in listeners)]
            result, _, _ = run_owned_services(supervisor, argv, env={}, timeout=5,
                               service_pass_fds=tuple((sock.fileno(),) for sock in listeners))
            self.assertEqual(result, 0)
            self.assertTrue(all(sock.fileno() >= 0 for sock in listeners))


if __name__ == '__main__':
    unittest.main()
