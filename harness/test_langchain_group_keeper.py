import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import unittest

KEEPER = Path(__file__).resolve().with_name('langchain_group_keeper.py')


class GroupKeeperTests(unittest.TestCase):
    def test_keeper_stays_alive_after_service_exits_and_can_be_signaled(self):
        read_fd, write_fd = os.pipe()
        process = None
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(write_fd),
                                        sys.executable, '-c', 'pass'],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, pass_fds=(write_fd,),
                                       start_new_session=True, env={})
            os.close(write_fd)
            write_fd = -1
            with selectors.DefaultSelector() as selector:
                selector.register(read_fd, selectors.EVENT_READ)
                self.assertTrue(selector.select(3), 'keeper did not report service exit')
                self.assertEqual(json.loads(os.read(read_fd, 4096)), {'returncode': 0})
            self.assertIsNone(process.poll())
            os.killpg(process.pid, signal.SIGKILL)
            self.assertEqual(process.wait(timeout=3), -signal.SIGKILL)
        finally:
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=3)
            os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)

    def test_keeper_group_signal_stops_descendant_after_service_exit(self):
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            child = 'import os,sys,time; os.write(int(sys.argv[1]),b"R"); time.sleep(3)'
            service = ('import subprocess,sys; '
                       'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]], '
                       'pass_fds=(int(sys.argv[2]),), stdout=subprocess.DEVNULL)')
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        sys.executable, '-c', service, child, str(witness_w)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, pass_fds=(status_w, witness_w),
                                       start_new_session=True, env={})
            os.close(status_w)
            os.close(witness_w)
            status_w = witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(3))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(3))
                self.assertEqual(os.read(witness_r, 1), b'R')
                self.assertIsNone(process.poll())
                os.killpg(process.pid, signal.SIGKILL)
                self.assertEqual(process.wait(timeout=3), -signal.SIGKILL)
                self.assertTrue(selector.select(1), 'descendant retained the witness pipe')
                self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=3)
            os.close(status_r)
            os.close(witness_r)
            if status_w >= 0:
                os.close(status_w)
            if witness_w >= 0:
                os.close(witness_w)


class KeeperReleaseTests(unittest.TestCase):
    def test_service_waits_for_release(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            code = 'import os,sys; os.write(int(sys.argv[1]), b"R")'
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '2', sys.executable,
                                        '-c', code, str(witness_w)],
                                       pass_fds=(status_w, control_r, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertFalse(selector.select(.1), 'service ran before release')
                selector.unregister(witness_r)
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                os.write(control_w, b'RELEASE\n')
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                selector.unregister(witness_r)
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_control_eof_prevents_service_launch(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '1', sys.executable,
                                        '-c', 'import os,sys; os.write(int(sys.argv[1]),b"X")',
                                        str(witness_w)], pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(control_w); control_w = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            self.assertNotEqual(process.wait(timeout=3), 0)
            self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_full_status_pipe_times_out_before_launch(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            os.set_blocking(status_w, False)
            while True:
                try:
                    os.write(status_w, b'x' * 4096)
                except BlockingIOError:
                    break
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '.2', sys.executable,
                                        '-c', 'import os,sys; os.write(int(sys.argv[1]),b"X")',
                                        str(witness_w)], pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            self.assertNotEqual(process.wait(timeout=3), 0)
            self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_full_exit_status_pipe_stops_keeper(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        process = None
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', sys.executable,
                                        '-c', 'pass'], pass_fds=(control_r, status_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
            os.set_blocking(status_w, False)
            while True:
                try:
                    os.write(status_w, b'x' * 4096)
                except BlockingIOError:
                    break
            os.write(control_w, b'RELEASE\n')
            self.assertEqual(process.wait(timeout=4), -signal.SIGKILL)
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w):
                if fd >= 0:
                    os.close(fd)

    def test_owner_channel_eof_stops_running_service_group(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            code = 'import os,sys,time; os.write(int(sys.argv[1]),b"R"); time.sleep(30)'
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', sys.executable,
                                        '-c', code, str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.write(control_w, b'RELEASE\n')
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                os.close(control_w); control_w = -1
                self.assertEqual(process.wait(timeout=2), -signal.SIGKILL)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_owner_eof_after_service_exit_closes_descendant_witness(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            child = 'import os,sys,time; os.write(int(sys.argv[1]),b"R"); time.sleep(30)'
            service = ('import subprocess,sys; '
                       'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]], '
                       'pass_fds=(int(sys.argv[2]),))')
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', sys.executable,
                                        '-c', service, child, str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.write(control_w, b'RELEASE\n')
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                os.close(control_w); control_w = -1
                self.assertEqual(process.wait(timeout=2), -signal.SIGKILL)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_owner_eof_during_blocked_status_stops_keeper(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            code = 'import os,sys; os.write(int(sys.argv[1]),b"R")'
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', sys.executable,
                                        '-c', code, str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.set_blocking(status_w, False)
                while True:
                    try:
                        os.write(status_w, b'x' * 4096)
                    except BlockingIOError:
                        break
                os.write(control_w, b'RELEASE\n')
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                os.close(control_w); control_w = -1
                self.assertEqual(process.wait(timeout=4), -signal.SIGKILL)
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_keeper_closes_explicit_service_descriptor_after_fork(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            code = 'import os,sys; os.write(int(sys.argv[1]),b"R")'
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', '--service-fds',
                                        str(witness_w), sys.executable, '-c', code, str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.write(control_w, b'RELEASE\n')
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'')
                self.assertIsNone(process.poll())
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_declared_mode_refuses_unlisted_descriptor_before_ready(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        declared_r, declared_w = os.pipe()
        extra_r, extra_w = os.pipe()
        process = None
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '2', '--service-fds',
                                        str(declared_w), sys.executable, '-c', 'pass'],
                                       pass_fds=(control_r, status_w, declared_w, extra_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(status_w); status_w = -1
            self.assertNotEqual(process.wait(timeout=3), 0)
            self.assertEqual(os.read(status_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, declared_r, declared_w, extra_r, extra_w):
                if fd >= 0:
                    os.close(fd)

    def test_blocked_status_write_observes_owner_eof(self):
        import importlib.util
        import threading
        import time
        spec = importlib.util.spec_from_file_location('keeper_under_test', KEEPER)
        keeper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(keeper)
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        errors = []
        try:
            os.set_blocking(status_w, False)
            while True:
                try:
                    os.write(status_w, b'x' * 4096)
                except BlockingIOError:
                    break
            def writer():
                try:
                    keeper.write_status(status_w, b'status\n', 5, control_r)
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=writer)
            thread.start()
            time.sleep(.1)
            self.assertTrue(thread.is_alive(), 'status write was not blocked')
            os.close(control_w); control_w = -1
            thread.join(timeout=1)
            self.assertFalse(thread.is_alive(), 'owner EOF did not interrupt status write')
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], RuntimeError)
            self.assertIn('owner channel', str(errors[0]))
        finally:
            for fd in (control_r, control_w, status_r, status_w):
                if fd >= 0:
                    os.close(fd)

    def test_declared_empty_service_set_starts_without_extra_descriptors(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        process = None
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '2', '--service-fds', '-',
                                        sys.executable, '-c', 'pass'],
                                       pass_fds=(control_r, status_w), start_new_session=True,
                                       env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.write(control_w, b'RELEASE\n')
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w):
                if fd >= 0:
                    os.close(fd)

    def test_exec_service_cannot_use_keeper_control_or_status_fds(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            code = ('import errno,os,sys; '
                    'fds=[int(x) for x in sys.argv[1:3]]; '
                    'result=[]; '
                    'exec("for fd in fds:\\n try: os.fstat(fd); result.append(False)\\n except OSError as e: result.append(e.errno == errno.EBADF)"); '
                    'os.write(int(sys.argv[3]), b"Y" if all(result) else b"N")')
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '3', '--service-fds',
                                        str(witness_w), sys.executable, '-c', code,
                                        str(control_r), str(status_w), str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                os.write(control_w, b'RELEASE\n')
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'Y')
                selector.unregister(witness_r)
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_exec_failure_is_distinct_from_service_exit_127(self):
        for command, expected in ((['/nonexistent-keeper-test-command'], True),
                                  ([sys.executable, '-c', 'raise SystemExit(127)'], False)):
            with self.subTest(command=command):
                control_r, control_w = os.pipe()
                status_r, status_w = os.pipe()
                process = None
                try:
                    process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                                '--control', str(control_r), '2', '--service-fds',
                                                '-', *command], pass_fds=(control_r, status_w),
                                               start_new_session=True, env={}, stderr=subprocess.DEVNULL)
                    os.close(control_r); control_r = -1
                    os.close(status_w); status_w = -1
                    with selectors.DefaultSelector() as selector:
                        selector.register(status_r, selectors.EVENT_READ)
                        self.assertTrue(selector.select(2))
                        self.assertEqual(json.loads(os.read(status_r, 4096)), {'state': 'ready', 'version': 1})
                        os.write(control_w, b'RELEASE\n')
                        self.assertTrue(selector.select(2))
                        result = json.loads(os.read(status_r, 4096))
                        self.assertEqual(result['returncode'], 127)
                        self.assertEqual(result.get('exec_failed', False), expected)
                finally:
                    if process is not None and process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=2)
                    for fd in (control_r, control_w, status_r, status_w):
                        if fd >= 0:
                            os.close(fd)

    def test_unexpected_parent_error_stops_started_service(self):
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        gate_r, gate_w = os.pipe()
        process = None
        try:
            bootstrap = ("import os,sys\n"
                         "sys.path.insert(0,sys.argv[1])\n"
                         "import langchain_group_keeper as k\n"
                         "sys.argv=sys.argv[2:]\n"
                         "def fail_wait(*args):\n"
                         " os.read(int(os.environ['GATE_FD']),1)\n"
                         " raise OSError('injected wait failure')\n"
                         "k.os.waitpid=fail_wait\n"
                         "k.main()\n")
            service = 'import os,sys,time; os.write(int(sys.argv[1]),b"R"); time.sleep(30)'
            process = subprocess.Popen([sys.executable, '-B', '-c', bootstrap, str(KEEPER.parent),
                                        str(KEEPER), str(status_w), sys.executable, '-c', service,
                                        str(witness_w)], pass_fds=(status_w, witness_w, gate_r),
                                       start_new_session=True, env={'GATE_FD': str(gate_r)},
                                       stderr=subprocess.DEVNULL)
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            os.close(gate_r); gate_r = -1
            with selectors.DefaultSelector() as selector:
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'R')
                os.write(gate_w, b'G')
                self.assertEqual(process.wait(timeout=2), -signal.SIGKILL)
                self.assertTrue(selector.select(2))
                self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (status_r, status_w, witness_r, witness_w, gate_r, gate_w):
                if fd >= 0:
                    os.close(fd)

    def test_release_followed_by_preexisting_eof_does_not_launch(self):
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            os.write(control_w, b'RELEASE\n')
            os.close(control_w); control_w = -1
            code = 'import os,sys; os.write(int(sys.argv[1]),b"X")'
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        '--control', str(control_r), '2', '--service-fds',
                                        str(witness_w), sys.executable, '-c', code, str(witness_w)],
                                       pass_fds=(control_r, status_w, witness_w),
                                       start_new_session=True, env={}, stderr=subprocess.DEVNULL)
            os.close(control_r); control_r = -1
            os.close(status_w); status_w = -1
            os.close(witness_w); witness_w = -1
            self.assertNotEqual(process.wait(timeout=3), 0)
            self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)

    def test_declared_mode_refuses_fd_above_lowered_soft_limit(self):
        import fcntl
        control_r, control_w = os.pipe()
        status_r, status_w = os.pipe()
        extra_r, extra_w = os.pipe()
        high_fd = fcntl.fcntl(extra_w, fcntl.F_DUPFD, 128)
        process = None
        try:
            bootstrap = ('import resource,runpy,sys; '
                         'resource.setrlimit(resource.RLIMIT_NOFILE,(64,resource.getrlimit(resource.RLIMIT_NOFILE)[1])); '
                         'sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name="__main__")')
            process = subprocess.Popen([sys.executable, '-B', '-c', bootstrap, str(KEEPER),
                                        str(status_w), '--control', str(control_r), '2',
                                        '--service-fds', '-', sys.executable, '-c', 'pass'],
                                       pass_fds=(control_r, status_w, high_fd),
                                       start_new_session=True, env={}, stderr=subprocess.PIPE)
            os.close(status_w); status_w = -1
            self.assertNotEqual(process.wait(timeout=3), 0)
            self.assertEqual(os.read(status_r, 1), b'')
            self.assertIn(b'Undeclared inherited descriptor', process.stderr.read())
            process.stderr.close()
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            for fd in (control_r, control_w, status_r, status_w, extra_r, extra_w, high_fd):
                if fd >= 0:
                    os.close(fd)
