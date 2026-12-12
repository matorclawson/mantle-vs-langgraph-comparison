import signal
import os
import socket
import subprocess
import sys
import unittest

from langchain_service_owner import read_ready_line, run_owned_services


class OwnerTests(unittest.TestCase):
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
        command = [sys.executable, '-c', 'import time; time.sleep(30)']
        children = []
        def interrupt(supervisor, services):
            self.assertTrue(all(process.poll() is None for process in services))
            children.extend(services)
            supervisor.send_signal(signal.SIGKILL)
        result = run_owned_services(command, [command, command], env={}, ready=interrupt, timeout=5)
        self.assertEqual(result, -signal.SIGKILL)
        self.assertEqual([process.returncode for process in children], [-signal.SIGKILL] * 2)

    def test_supervisor_timeout_reaps_direct_services(self):
        command = [sys.executable, '-c', 'import time; time.sleep(30)']
        children = []
        def capture(supervisor, services):
            children.extend((supervisor, *services))
        with self.assertRaises(subprocess.TimeoutExpired):
            run_owned_services(command, [command, command], env={}, ready=capture, timeout=0.2)
        self.assertEqual([process.returncode for process in children], [-signal.SIGKILL] * 3)

    def test_each_service_inherits_its_reserved_listener(self):
        with socket.socket() as first, socket.socket() as second:
            first.bind(('127.0.0.1', 0))
            second.bind(('127.0.0.1', 0))
            listeners = (first, second)
            argv = [[sys.executable, '-c',
                     'import socket,sys,time; s=socket.socket(fileno=int(sys.argv[1])); '
                     's.listen(); time.sleep(30)', str(sock.fileno())] for sock in listeners]
            supervisor = [sys.executable, '-c', 'import time; time.sleep(30)']
            def inspect(process, services):
                import time
                deadline = time.monotonic() + 3
                for sock in listeners:
                    while True:
                        try:
                            with socket.create_connection(sock.getsockname(), timeout=0.1):
                                break
                        except OSError:
                            if time.monotonic() >= deadline:
                                raise
                            time.sleep(0.01)
                process.send_signal(signal.SIGKILL)
            run_owned_services(supervisor, argv, env={}, ready=inspect, timeout=5,
                               service_pass_fds=tuple((sock.fileno(),) for sock in listeners))
            self.assertTrue(all(sock.fileno() >= 0 for sock in listeners))


if __name__ == '__main__':
    unittest.main()
