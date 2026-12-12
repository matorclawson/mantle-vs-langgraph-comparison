"""Own a native worker's loopback listener, startup and shutdown."""
import json
import os
import selectors
import signal
import subprocess
import time
from contextlib import contextmanager
from reserved_listener import service_listener


def read_record(stream, timeout):
    deadline = time.monotonic() + timeout
    data = b''
    limit = 4 * 1024 * 1024  # shutdown receipts can include usage for every conversation
    os.set_blocking(stream.fileno(), False)
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while b'\n' not in data:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('worker did not report its state')
            chunk = os.read(stream.fileno(), min(65536, limit + 1 - len(data)))
            if not chunk:
                raise RuntimeError('worker exited before reporting its state')
            data += chunk
            if len(data) > limit:
                raise ValueError('worker state message is too large')
    try:
        record = json.loads(data.split(b'\n', 1)[0])
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError('worker returned invalid state') from exc
    if not isinstance(record, dict):
        raise RuntimeError('worker state must be an object')
    return record


@contextmanager
def worker_process(argv, binding, *, cwd, env, timeout=15, on_stopped=None, stderr=None, listener=None):
    """Yield (port, ready); close stdin and verify the stopped worker on exit."""
    if timeout <= 0:
        raise ValueError('timeout must be positive')
    with service_listener(listener) as listener:
        port = listener.getsockname()[1]
        proc = subprocess.Popen(
            [*argv, '--listener-fd', str(listener.fileno())], cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if stderr is None else stderr,
            pass_fds=(listener.fileno(),), start_new_session=True,
        )
        try:
            proc.stdin.write((json.dumps(binding) + '\n').encode())
            proc.stdin.flush()
            ready = read_record(proc.stdout, timeout)
            if ready.get('state') != 'ready':
                raise RuntimeError('worker did not become ready')
            try:
                yield port, ready
            finally:
                proc.stdin.close()
                stopped = read_record(proc.stdout, timeout)
                if stopped.get('state') != 'stopped':
                    raise RuntimeError('worker did not report shutdown')
                if proc.wait(timeout=timeout) != 0:
                    raise RuntimeError('worker exited unsuccessfully')
                if on_stopped is not None:
                    on_stopped(stopped)
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=2)
            if proc.stdout:
                proc.stdout.close()
