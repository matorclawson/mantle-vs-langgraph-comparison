import signal
import json
import os
import queue
import selectors
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from contextlib import ExitStack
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

    def test_external_supervisor_kill_stops_same_group_descendants(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory, ExitStack() as stack:
            children = [str(Path(directory) / f'child-{n}') for n in range(2)]
            pipes = [os.pipe() for _ in range(2)]
            readers = [stack.enter_context(os.fdopen(read_fd, 'rb', buffering=0)) for read_fd, _ in pipes]
            writers = [stack.enter_context(os.fdopen(write_fd, 'wb', buffering=0)) for _, write_fd in pipes]
            script = ('import pathlib,subprocess,sys,time; '
                      'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2],sys.argv[3]], '
                      'pass_fds=(int(sys.argv[3]),)); '
                      'p=pathlib.Path(sys.argv[2]+".ready"); '
                      'deadline=time.monotonic()+3; '
                      '\nwhile not p.exists() and time.monotonic()<deadline: time.sleep(.01)\n'
                      'assert p.exists(); '
                      'print("READY",flush=True); time.sleep(8)')
            descendant = ('import pathlib,sys,time; pathlib.Path(sys.argv[1]+".ready").touch(); time.sleep(2); '
                          'pathlib.Path(sys.argv[1]).write_text("survived")')
            services = [[sys.executable, '-c', script, descendant, marker, str(writer.fileno())]
                        for marker, writer in zip(children, writers)]
            supervisor = [sys.executable, '-c', 'import time; time.sleep(8)']
            started, outcomes = queue.Queue(), queue.Queue()
            release = threading.Event()
            real_popen = subprocess.Popen
            def launch(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                if args[0] == supervisor:
                    real_wait = process.wait
                    def guarded_wait(*wait_args, **wait_kwargs):
                        if not release.wait(5):
                            raise TimeoutError('Test did not release supervisor wait')
                        return real_wait(*wait_args, **wait_kwargs)
                    process.wait = guarded_wait
                    started.put(process)
                return process
            def run_owner():
                try:
                    outcomes.put(run_owned_services(supervisor, services, env={}, timeout=6,
                        service_pass_fds=tuple((writer.fileno(),) for writer in writers)))
                except BaseException as exc:
                    outcomes.put(exc)
            with patch('langchain_service_owner.subprocess.Popen', side_effect=launch):
                thread = threading.Thread(target=run_owner)
                thread.start()
                try:
                    process = started.get(timeout=5)
                    for writer in writers:
                        writer.close()
                    # Its direct parent is this test process and wait is held,
                    # so its PID cannot be reused before this signal.
                    os.kill(process.pid, signal.SIGKILL)
                finally:
                    release.set()
                thread.join(timeout=8)
            self.assertFalse(thread.is_alive())
            result = outcomes.get_nowait()
            if isinstance(result, BaseException):
                raise result
            self.assertEqual(result[0], -signal.SIGKILL)
            self.assertEqual(result[1], (-signal.SIGKILL, -signal.SIGKILL))
            with selectors.DefaultSelector() as selector:
                for reader in readers:
                    selector.register(reader, selectors.EVENT_READ)
                deadline = time.monotonic() + .5
                while selector.get_map():
                    ready = selector.select(timeout=max(0, deadline - time.monotonic()))
                    self.assertTrue(ready, 'a fixture descendant still holds its pipe')
                    for key, _ in ready:
                        self.assertEqual(os.read(key.fd, 1), b'')
                        selector.unregister(key.fileobj)
            time.sleep(2.2)
            self.assertFalse(any(Path(path).exists() for path in children))

    def test_supervisor_timeout_reaps_direct_services(self):
        command = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'import time; time.sleep(30)']
        with self.assertRaises(subprocess.TimeoutExpired):
            run_owned_services(supervisor, [command, command], env={}, timeout=0.3)

    def test_exited_service_leader_is_reported_as_unverified(self):
        exited = [sys.executable, '-c', 'print("READY",flush=True)']
        running = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'import time; time.sleep(.3)']
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            receipt = Path(directory) / 'receipt.json'
            with self.assertRaisesRegex(RuntimeError, 'leader-exited'):
                run_owned_services(supervisor, [exited, running], env={}, timeout=5,
                                   receipt_path=receipt)
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})

    def test_exited_leader_group_signal_closes_fixture_descendant_pipe(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory, ExitStack() as stack:
            read_fd, write_fd = os.pipe()
            reader = stack.enter_context(os.fdopen(read_fd, 'rb', buffering=0))
            writer = stack.enter_context(os.fdopen(write_fd, 'wb', buffering=0))
            ready = str(Path(directory) / 'child-ready')
            child = 'import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(2)'
            leader = ('import pathlib,subprocess,sys,time; '
                      'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]], '
                      'pass_fds=(int(sys.argv[3]),)); '
                      'p=pathlib.Path(sys.argv[2]); deadline=time.monotonic()+3; '
                      '\nwhile not p.exists() and time.monotonic()<deadline: time.sleep(.01)\n'
                      'assert p.exists(); print("READY",flush=True)')
            first = [sys.executable, '-c', leader, child, ready, str(writer.fileno())]
            second = [sys.executable, '-c', 'import time; time.sleep(.3); print("READY",flush=True); time.sleep(30)']
            receipt = Path(directory) / 'receipt.json'
            with self.assertRaisesRegex(RuntimeError, 'leader-exited'):
                run_owned_services([sys.executable, '-c', 'pass'], [first, second], env={}, timeout=5,
                    service_pass_fds=((writer.fileno(),), ()), receipt_path=receipt)
            writer.close()
            with selectors.DefaultSelector() as selector:
                selector.register(reader, selectors.EVENT_READ)
                self.assertTrue(selector.select(.5), 'fixture descendant still holds its pipe')
                self.assertEqual(os.read(reader.fileno(), 1), b'')
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})

    def test_readiness_timeout_prevents_supervisor_start(self):
        command = [sys.executable, '-c', 'import time; time.sleep(30)']
        with self.assertRaises(TimeoutError):
            run_owned_services(['/does/not/exist'], [command, command], env={}, timeout=0.2)

    def test_second_service_starts_only_after_first_is_ready(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            marker = str(Path(directory) / 'first-ready')
            first = [sys.executable, '-c', 'import pathlib,sys,time; time.sleep(.2); '
                     'pathlib.Path(sys.argv[1]).touch(); print("READY",flush=True); time.sleep(30)', marker]
            second = [sys.executable, '-c', 'import pathlib,sys,time; '
                      'assert pathlib.Path(sys.argv[1]).exists(); print("READY",flush=True); time.sleep(30)', marker]
            result, _, _ = run_owned_services([sys.executable, '-c', 'pass'], [first, second], env={}, timeout=5)
            self.assertEqual(result, 0)

    def test_first_service_readiness_failure_prevents_second_launch(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            marker = Path(directory) / 'second-started'
            first = [sys.executable, '-c', 'import time; print("BAD",flush=True); time.sleep(30)']
            second = [sys.executable, '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).touch()', str(marker)]
            with self.assertRaisesRegex(RuntimeError, 'readiness'):
                run_owned_services([sys.executable, '-c', 'pass'], [first, second], env={}, timeout=5)
            self.assertFalse(marker.exists())

    def test_first_service_exit_during_second_startup_prevents_supervisor(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            marker = Path(directory) / 'supervisor-started'
            first = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(.05)']
            second = [sys.executable, '-c', 'import time; time.sleep(.3); print("READY",flush=True); time.sleep(30)']
            supervisor = [sys.executable, '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).touch()', str(marker)]
            with self.assertRaisesRegex(RuntimeError, 'leader-exited'):
                run_owned_services(supervisor, [first, second], env={}, timeout=5)
            self.assertFalse(marker.exists())

    def test_service_exit_stops_running_supervisor_and_leaves_unknown_receipt(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            root = Path(directory)
            marker, receipt = root / 'supervisor-survived', root / 'receipt.json'
            first = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(.2)']
            second = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
            supervisor = [sys.executable, '-c', 'import pathlib,sys,time; time.sleep(1); '
                          'pathlib.Path(sys.argv[1]).touch()', str(marker)]
            with self.assertRaisesRegex(RuntimeError, 'leader-exited'):
                run_owned_services(supervisor, [first, second], env={}, timeout=5, receipt_path=receipt)
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})
            time.sleep(1.1)
            self.assertFalse(marker.exists())

    def test_worker_json_readiness_and_binding_input(self):
        worker = [sys.executable, '-c',
                  'import json,subprocess,sys,time; '
                  'subprocess.Popen([sys.executable,"-c","import time; time.sleep(8)"],stdout=subprocess.DEVNULL); '
                  'assert json.loads(sys.stdin.readline()) == {"fixture": 1}; '
                  'print(json.dumps({"state":"ready"}),flush=True); sys.stdin.read(); '
                  'print(json.dumps({"state":"stopped","usage":"x"*8000}),flush=True)']
        other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
        supervisor = [sys.executable, '-c', 'pass']
        result, children, records = run_owned_services(supervisor, [other, worker], env={}, timeout=5,
            service_inputs=(None, b'{"fixture":1}\n'), service_protocols=('line', 'worker-json'))
        self.assertEqual(result, 0)
        self.assertEqual(children, (-signal.SIGKILL, 0))
        self.assertEqual(records, ({'state': 'stopped', 'usage': 'x' * 8000},))

    def test_each_service_receives_only_its_environment_and_working_directory(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            first, second = Path(directory) / 'mcp', Path(directory) / 'worker'
            first.mkdir()
            second.mkdir()
            script = ('import os,sys,time; assert os.getcwd()==sys.argv[1]; '
                      'assert os.environ.get("SERVICE_ID")==sys.argv[2]; '
                      'assert "SUPERVISOR_ONLY" not in os.environ; '
                      'print("READY",flush=True); time.sleep(30)')
            services = [[sys.executable, '-c', script, str(path), role]
                        for path, role in ((first, 'mcp'), (second, 'worker'))]
            supervisor = [sys.executable, '-c',
                          'import os; assert os.environ["SUPERVISOR_ONLY"]=="yes"; '
                          'assert "SERVICE_ID" not in os.environ']
            result, _, _ = run_owned_services(supervisor, services,
                env={'SUPERVISOR_ONLY': 'yes'}, timeout=5,
                service_envs=({'SERVICE_ID': 'mcp'}, {'SERVICE_ID': 'worker'}),
                service_cwds=(first, second))
            self.assertEqual(result, 0)

    def test_invalid_service_working_directory_is_rejected_before_launch(self):
        with self.assertRaises(ValueError):
            run_owned_services(['/does/not/exist'], [['/does/not/exist']] * 2,
                               env={}, timeout=5, service_cwds=('relative', None))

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
            worker = [sys.executable, '-c', 'import subprocess,sys; '
                      'subprocess.Popen([sys.executable,"-c","import time; time.sleep(8)"],stdout=subprocess.DEVNULL); '
                      'sys.stdin.readline(); '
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

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS empty zombie process group behavior')
    def test_empty_graceful_worker_group_refuses_permission_error(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            receipt = Path(directory) / 'receipt.json'
            worker = [sys.executable, '-c', 'import sys; sys.stdin.readline(); '
                      'print("{\\"state\\":\\"ready\\"}",flush=True); sys.stdin.read(); '
                      'print("{\\"state\\":\\"stopped\\"}",flush=True)']
            other = [sys.executable, '-c', 'import time; print("READY",flush=True); time.sleep(30)']
            with self.assertRaisesRegex(RuntimeError, 'PermissionError'):
                run_owned_services([sys.executable, '-c', 'pass'], [other, worker], env={}, timeout=5,
                    service_inputs=(None, b'{}\n'), service_protocols=('line', 'worker-json'),
                    receipt_path=receipt)
            self.assertEqual(json.loads(receipt.read_text()), {'state': 'unknown'})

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
