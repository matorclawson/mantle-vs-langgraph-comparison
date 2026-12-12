"""Supervise the token-protected mock service on an owned loopback listener."""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from reserved_listener import service_listener

ROOT = Path(__file__).resolve().parents[1]


def _status(port, token, *, timeout=1):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
        'protocolVersion': '2025-03-26', 'capabilities': {},
        'clientInfo': {'name': 'runner', 'version': '1'}}})
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    try:
        conn.request('POST', '/mcp', body, headers)
        response = conn.getresponse()
        return response.status
    finally:
        conn.close()


@contextmanager
def mock_mcp(python, capability, *, log_path, timeout=30, command=None, listener=None):
    if not isinstance(capability, str) or len(capability) < 24 or timeout <= 0:
        raise ValueError('Expected a capability and a positive timeout')
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'TMPDIR', 'LANG') if key in os.environ}
    env.update(MCP_BANKING_TOKEN=capability, MCP_BIND_HOST='127.0.0.1',
               AUTH_ENABLED='true', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(ROOT))
    with service_listener(listener) as listener, open(log_path, 'x', encoding='utf-8') as log:
        port = listener.getsockname()[1]
        argv = command or [str(python), '-B', str(ROOT / 'harness' / 'adapter_mcp_child.py')]
        process = subprocess.Popen([*argv, str(listener.fileno())], cwd=ROOT, env=env,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   pass_fds=(listener.fileno(),), start_new_session=True)
        try:
            deadline = time.monotonic() + timeout
            while True:
                if process.poll() is not None:
                    raise RuntimeError('Mock MCP exited during startup')
                try:
                    missing = _status(port, None)
                    right = _status(port, capability)
                    if missing != 401 or not 200 <= right < 300:
                        raise RuntimeError('Mock MCP authentication check failed')
                    break
                except (ConnectionError, OSError, http.client.HTTPException):
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Mock MCP startup timed out')
                    time.sleep(.05)
            yield port
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
            listener.close()
