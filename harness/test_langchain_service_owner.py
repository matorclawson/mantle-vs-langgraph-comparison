import signal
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


if __name__ == '__main__':
    unittest.main()
