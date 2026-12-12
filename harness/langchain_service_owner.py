"""Experimental direct-parent owner; not yet wired into the joined driver."""
import os
import json
import selectors
import signal
import subprocess
import time
import http.client
from pathlib import Path
import tempfile

from adapter_mcp import _status
from adapter_process import read_record


def read_ready_line(fd, timeout):
    """Read one bounded readiness line without consuming later protocol bytes."""
    if type(fd) is not int or fd < 0 or type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('Expected a descriptor and a positive timeout at most 60 seconds')
    deadline = time.monotonic() + timeout
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Service readiness timed out')
            chunk = os.read(fd, 1)
            if not chunk:
                raise RuntimeError('Service closed before readiness')
            if chunk == b'\n':
                return bytes(data)
            data.extend(chunk)
            if len(data) > 4096:
                raise ValueError('Service readiness line too long')


def write_startup(fd, data, deadline):
    """Write startup bytes without blocking past the shared monotonic deadline."""
    os.set_blocking(fd, False)
    offset = 0
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        while offset < len(data):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Service startup write timed out')
            try:
                count = os.write(fd, data[offset:])
            except BlockingIOError:
                continue
            if count <= 0:
                raise RuntimeError('Service startup write made no progress')
            offset += count


def service_status(process):
    """Observe exit without reaping the owned leader or releasing its PID."""
    return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)


def service_exited(process):
    return service_status(process) is not None


def wait_service_status(process, deadline):
    while True:
        status = service_status(process)
        if status is not None:
            return status
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Worker shutdown timed out')
        time.sleep(min(.02, remaining))


def wait_mcp_ready(process, port, capability, deadline):
    """Require unauthenticated refusal and authenticated success on loopback."""
    while True:
        if service_exited(process):
            raise RuntimeError('MCP exited during startup')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('MCP readiness timed out')
        try:
            missing = _status(port, None, timeout=min(1, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('MCP readiness timed out')
            right = _status(port, capability, timeout=min(1, remaining))
            if missing != 401 or not 200 <= right < 300:
                raise RuntimeError('MCP authentication check failed')
            return
        except (ConnectionError, OSError, http.client.HTTPException):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('MCP readiness timed out')
            time.sleep(min(.05, remaining))


def write_receipt(path, value, *, initial=False):
    """Publish bounded owner evidence in a caller-owned, unredirected directory."""
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent or not path.parent.is_dir():
        raise ValueError('Expected an absolute receipt path in an unredirected directory')
    payload = (json.dumps(value, separators=(',', ':')) + '\n').encode()
    if len(payload) > 4 * 1024 * 1024 + 4096:
        raise ValueError('Owner receipt is too large')
    if initial:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        return
    fd, temporary = tempfile.mkstemp(prefix='.owner-receipt-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run_owned_services(supervisor_argv, service_argvs, *, env, timeout,
                       service_pass_fds=((), ()), service_inputs=(None, None),
                       service_protocols=('line', 'line'), mcp_readiness=None,
                       receipt_path=None, service_envs=None, service_cwds=None):
    """Own two direct service children until the direct supervisor exits.

    Services must write READY followed by a newline. This prototype
    does not admit evaluation and cannot account for escaped grandchildren.
    """
    if len(service_argvs) != 2:
        raise ValueError('Expected exactly two services')
    if service_envs is None:
        service_envs = (env, env)
    if (not isinstance(service_envs, (tuple, list)) or len(service_envs) != 2
            or any(not isinstance(item, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                                      for k, v in item.items()) for item in service_envs)):
        raise ValueError('Expected two explicit service environments')
    if service_cwds is None:
        service_cwds = (None, None)
    if (not isinstance(service_cwds, (tuple, list)) or len(service_cwds) != 2
            or any(cwd is not None and (not isinstance(cwd, (str, Path)) or not Path(cwd).is_absolute()
                                        or Path(cwd).resolve() != Path(cwd) or not Path(cwd).is_dir())
                   for cwd in service_cwds)):
        raise ValueError('Expected two unredirected absolute service working directories')
    if (not isinstance(service_inputs, (tuple, list)) or len(service_inputs) != 2
            or any(value is not None and (not isinstance(value, bytes) or len(value) > 4096)
                   for value in service_inputs)
            or not isinstance(service_protocols, (tuple, list)) or len(service_protocols) != 2
            or any(value not in ('line', 'worker-json', 'mcp-http') for value in service_protocols)):
        raise ValueError('Expected two service inputs and readiness protocols')
    if 'mcp-http' in service_protocols:
        if (service_protocols.count('mcp-http') != 1 or not isinstance(mcp_readiness, tuple)
                or len(mcp_readiness) != 2 or type(mcp_readiness[0]) is not int
                or not 1 <= mcp_readiness[0] <= 65535 or not isinstance(mcp_readiness[1], str)
                or len(mcp_readiness[1]) < 24):
            raise ValueError('Expected one MCP port and capability')
    elif mcp_readiness is not None:
        raise ValueError('Unexpected MCP readiness settings')
    if (not isinstance(service_pass_fds, (tuple, list)) or len(service_pass_fds) != 2
            or any(not isinstance(fds, (tuple, list)) or any(type(fd) is not int or fd < 3 for fd in fds)
                   or len(set(fds)) != len(fds) for fds in service_pass_fds)):
        raise ValueError('Expected two valid service descriptor lists')
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('Supervisor timeout must be positive and at most 60 seconds')
    if any(not hasattr(os, name) for name in ('waitid', 'P_PID', 'WEXITED', 'WNOHANG', 'WNOWAIT', 'CLD_EXITED')):
        raise RuntimeError('Non-reaping service observation is unavailable')
    if receipt_path is not None:
        write_receipt(receipt_path, {'state': 'unknown'}, initial=True)
    services = []
    supervisor = None
    shutdown_records = []
    gracefully_stopped = set()
    deadline = time.monotonic() + timeout
    try:
        for argv, fds, service_input, service_env, cwd, protocol in zip(
                service_argvs, service_pass_fds, service_inputs, service_envs, service_cwds,
                service_protocols):
            services.append(subprocess.Popen(argv, env=service_env, cwd=cwd, start_new_session=True,
                                             pass_fds=tuple(fds),
                                             stdin=subprocess.PIPE if service_input is not None else subprocess.DEVNULL,
                                             stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL))
            if service_input is not None:
                write_startup(services[-1].stdin.fileno(), service_input, deadline)
            service = services[-1]
            if protocol == 'mcp-http':
                wait_mcp_ready(service, *mcp_readiness, deadline)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError('Service failed readiness')
            line = read_ready_line(service.stdout.fileno(), remaining)
            if protocol == 'line':
                valid = line == b'READY'
            else:
                try:
                    record = json.loads(line)
                    valid = isinstance(record, dict) and record.get('state') == 'ready'
                except (ValueError, UnicodeError):
                    valid = False
            if not valid:
                raise RuntimeError('Service failed readiness')
        if any(service_exited(service) for service in services):
            raise RuntimeError('A service exited before supervisor launch')
        supervisor = subprocess.Popen(supervisor_argv, env=env, start_new_session=True,
                                      stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        while True:
            if any(service_exited(service) for service in services):
                raise RuntimeError('A service exited while the supervisor was running')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(supervisor_argv, timeout)
            try:
                result = supervisor.wait(timeout=min(.05, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        if any(service_exited(service) for service in services):
            raise RuntimeError('A service exited before supervisor completion')
        if result == 0:
            for service, protocol in zip(services, service_protocols):
                if protocol != 'worker-json':
                    continue
                if service.stdin is None:
                    raise RuntimeError('Worker shutdown requires stdin')
                service.stdin.close()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Worker shutdown timed out')
                record = read_record(service.stdout, remaining)
                if not isinstance(record, dict) or record.get('state') != 'stopped':
                    raise RuntimeError('Worker did not report shutdown')
                status = wait_service_status(service, deadline)
                if status.si_code != os.CLD_EXITED or status.si_status != 0:
                    raise RuntimeError('Worker did not exit successfully')
                shutdown_records.append(record)
                gracefully_stopped.add(service)
    finally:
        cleanup_errors = []
        for process in ([supervisor] if supervisor is not None else []) + services:
            try:
                if process in services:
                    if service_exited(process) and process not in gracefully_stopped:
                        cleanup_errors.append(('leader-exited', process.pid,
                                               RuntimeError('group teardown unverified')))
                    # The direct child has not been reaped, so its PID cannot
                    # be reused before this group signal, even if it exited.
                    os.killpg(process.pid, signal.SIGKILL)
                elif process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as exc:
                cleanup_errors.append(('signal', process.pid, exc))
        for process in ([supervisor] if supervisor is not None else []) + services:
            try:
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired) as exc:
                cleanup_errors.append(('wait', process.pid, exc))
        for service in services:
            for stream in (service.stdin, service.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError as exc:
                        cleanup_errors.append(('close', service.pid, exc))
        if cleanup_errors:
            raise RuntimeError('Service cleanup incomplete: ' + ', '.join(
                f'{operation} pid {pid}: {type(exc).__name__}'
                for operation, pid, exc in cleanup_errors))
    if receipt_path is not None:
        write_receipt(receipt_path, {'state': 'finished', 'supervisor_returncode': result,
                                   'service_returncodes': [service.returncode for service in services],
                                   'worker_shutdown': shutdown_records})
    return result, tuple(service.returncode for service in services), tuple(shutdown_records)
