import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

from langchain_sandbox_launch import inherited_listeners, launch_probe
from reserved_listener import reserve_joined_listeners

PROBE = Path(__file__).with_name('langchain_sandbox_probe.py').resolve()


class SandboxLaunchTests(unittest.TestCase):
    def test_launch_holds_and_passes_exact_reservations(self):
        with reserve_joined_listeners() as listeners:
            ports = {role: sock.getsockname()[1] for role, sock in listeners.items()}
            with patch('langchain_sandbox_launch.subprocess.run') as mocked:
                launch_probe(sys.executable, PROBE, listeners, env={'PATH': '/usr/bin:/bin'}, timeout=5)
                args, kwargs = mocked.call_args
            self.assertEqual(args[0][:2], ['/usr/bin/sandbox-exec', '-p'])
            mapping = json.loads(args[0][-1])
            self.assertEqual(set(kwargs['pass_fds']), set(mapping.values()))
            for port in ports.values():
                self.assertIn(f'localhost:{port}', args[0][2])
                with socket.socket() as competing, self.assertRaises(OSError):
                    competing.bind(('127.0.0.1', port))
            # Exercise real exec and descriptor handoff without claiming sandbox qualification.
            result = subprocess.run(args[0][3:], **kwargs)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['ports'], ports)
            self.assertTrue(all(sock.fileno() >= 0 for sock in listeners.values()))

    def test_rejects_arbitrary_program_and_credential_environment(self):
        with reserve_joined_listeners() as listeners:
            for probe, env in ((Path('/tmp/evaluator.py'), {}), (PROBE, {'OPENAI_API_KEY': 'x'})):
                with self.assertRaises(ValueError):
                    launch_probe(sys.executable, probe, listeners, env=env, timeout=5)

    def test_rejects_bad_descriptor_map(self):
        with self.assertRaises(ValueError):
            with inherited_listeners({'worker': 2}):
                pass


if __name__ == '__main__':
    unittest.main()
