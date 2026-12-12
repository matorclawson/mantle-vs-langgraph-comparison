import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

from langchain_sandbox_launch import OUTPUT_LIMIT, _run_bounded, inherited_listeners, launch_probe
from reserved_listener import reserve_joined_listeners

PROBE = Path(__file__).with_name('langchain_sandbox_probe.py').resolve()


class SandboxLaunchTests(unittest.TestCase):
    def test_launch_holds_and_passes_exact_reservations(self):
        with reserve_joined_listeners() as listeners:
            ports = {role: sock.getsockname()[1] for role, sock in listeners.items()}
            with patch('langchain_sandbox_launch._run_bounded') as mocked:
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
            result = _run_bounded(args[0][3:], **kwargs)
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

    def test_output_is_bounded_and_truncation_explicit(self):
        result = _run_bounded([sys.executable, '-c',
            'import os; os.write(1,b"x"*70000); os.write(2,b"y"*70001)'],
            env={}, pass_fds=(), timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((len(result.stdout), len(result.stderr)), (OUTPUT_LIMIT, OUTPUT_LIMIT))
        self.assertTrue(result.stdout_truncated and result.stderr_truncated)

    def test_timeout_kills_group_holding_pipes(self):
        code = ('import subprocess,sys; '
                'subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"]); '
                'print("started",flush=True)')
        with self.assertRaises(subprocess.TimeoutExpired):
            _run_bounded([sys.executable, '-c', code], env={}, pass_fds=(), timeout=0.3)


if __name__ == '__main__':
    unittest.main()
