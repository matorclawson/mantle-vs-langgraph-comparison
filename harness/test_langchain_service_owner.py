import signal
import socket
import subprocess
import sys
import unittest

from langchain_service_owner import run_owned_services


class OwnerTests(unittest.TestCase):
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
