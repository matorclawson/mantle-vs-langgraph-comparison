import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import unittest

from adapter_mcp import mock_mcp, _status

ROOT = Path(__file__).resolve().parents[1]
FAKE = r'''
import http.server, os, socket, sys
assert 'OPENAI_API_KEY' not in os.environ and 'RASA_LICENSE' not in os.environ
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        valid = self.headers.get('Authorization') == 'Bearer ' + os.environ['MCP_BANKING_TOKEN']
        self.send_response(200 if valid else 401)
        self.send_header('Content-Length', '0')
        self.end_headers()
s = http.server.HTTPServer(('127.0.0.1', 0), Handler, bind_and_activate=False)
s.socket = socket.socket(fileno=int(sys.argv[1]))
s.server_address = s.socket.getsockname()
s.serve_forever()
'''


class MockMcpTests(unittest.TestCase):
    def test_reserved_listener_authentication_and_ownership(self):
        with TemporaryDirectory(dir=ROOT) as path, socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            reserved = listener.getsockname()[1]
            with mock_mcp(sys.executable, 'x' * 32, log_path=Path(path) / 'mcp.log',
                          timeout=3, command=[sys.executable, '-c', FAKE], listener=listener) as port:
                self.assertEqual(port, reserved)
                self.assertEqual(_status(port, 'wrong'), 401)
                self.assertEqual(_status(port, 'x' * 32), 200)
            self.assertEqual(listener.getsockname()[1], reserved)

    def test_authentication_and_shutdown_without_provider_keys(self):
        with TemporaryDirectory(dir=ROOT) as path:
            with mock_mcp(sys.executable, 'x' * 32, log_path=Path(path) / 'mcp.log',
                          timeout=3, command=[sys.executable, '-c', FAKE]) as port:
                self.assertEqual(_status(port, 'wrong'), 401)
                self.assertEqual(_status(port, 'x' * 32), 200)
            with socket.socket() as probe:
                self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0)
