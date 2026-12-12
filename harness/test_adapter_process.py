"""Provider-free lifecycle tests with an inherited loopback listener."""
import os
from pathlib import Path
import socket
import sys
import unittest

from adapter_process import worker_process

ROOT = Path(__file__).resolve().parents[1]
WORKER = r'''import json,socket,sys
fd=int(sys.argv[sys.argv.index('--listener-fd')+1]); listener=socket.socket(fileno=fd)
binding=json.loads(sys.stdin.readline()); assert binding['fixture']=='scripted'
print(json.dumps({'state':'ready','profile':'fixture'}),flush=True)
connection,_=listener.accept(); connection.sendall(b'ok'); connection.close()
sys.stdin.read(); listener.close(); print(json.dumps({"state":"stopped"}),flush=True)
'''


class ProcessTests(unittest.TestCase):
    def test_reserved_worker_listener_and_shutdown(self):
        records = []
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            reserved = listener.getsockname()[1]
            with worker_process([sys.executable, '-c', WORKER], {'fixture': 'scripted'},
                                cwd=ROOT, env=dict(os.environ), timeout=3,
                                on_stopped=records.append, listener=listener) as (port, _):
                self.assertEqual(port, reserved)
                with socket.create_connection(('127.0.0.1', port), timeout=2) as client:
                    self.assertEqual(client.recv(2), b'ok')
            self.assertEqual(listener.getsockname()[1], reserved)
        self.assertEqual(records, [{'state': 'stopped'}])

    def test_listener_and_shutdown(self):
        with worker_process([sys.executable, '-c', WORKER], {'fixture': 'scripted'},
                            cwd=ROOT, env=dict(os.environ), timeout=3) as (port, ready):
            self.assertEqual(ready['profile'], 'fixture')
            with socket.create_connection(('127.0.0.1', port), timeout=2) as client:
                self.assertEqual(client.recv(2), b'ok')
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0)

    def test_shutdown_record_survives_evaluator_failure(self):
        records = []
        with self.assertRaisesRegex(RuntimeError, 'evaluation failed'):
            with worker_process([sys.executable, '-c', WORKER], {'fixture': 'scripted'},
                                cwd=ROOT, env=dict(os.environ), timeout=3,
                                on_stopped=records.append) as (port, _ready):
                with socket.create_connection(('127.0.0.1', port), timeout=2) as client:
                    self.assertEqual(client.recv(2), b'ok')
                raise RuntimeError('evaluation failed')
        self.assertEqual(records, [{'state': 'stopped'}])

    def test_invalid_ready_is_refused(self):
        with self.assertRaises(RuntimeError):
            with worker_process([sys.executable, '-c', 'print("bad",flush=True)'], {},
                                cwd=ROOT, env=dict(os.environ), timeout=2):
                self.fail('invalid readiness was accepted')


if __name__ == '__main__':
    unittest.main()
