"""Start a qualification process with the reserved sockets under sandbox-exec.

This is transport only: a successful launch is not sandbox qualification and
this module deliberately provides no entry point for the joined evaluator.
"""
import json
import math
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from langchain_sandbox_profile import profile_for_loopback_ports
from reserved_listener import JOINED_ROLES, validate_joined_listeners

SANDBOX_EXEC = '/usr/bin/sandbox-exec'
OUTPUT_LIMIT = 65536


def _keeper_record(line):
    """Reject ambiguous JSON status records from the keeper."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate keeper status field')
            result[key] = value
        return result

    record = json.loads(line, object_pairs_hook=unique_object)
    if not isinstance(record, dict):
        raise ValueError('Keeper status must be an object')
    return record


def _keeper_ready(record):
    if (set(record) != {'state', 'version'} or record['state'] != 'ready'
            or type(record['version']) is not int or record['version'] != 1):
        raise RuntimeError('Keeper readiness invalid')


def _keeper_exit(record):
    if set(record) != {'returncode'} or type(record['returncode']) is not int:
        raise RuntimeError('Probe exec failed or exit status invalid')
    return record['returncode']


@dataclass(frozen=True)
class ProbeResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool


def _validate_timeout(timeout):
    if type(timeout) not in (int, float) or not 0 < timeout <= 60 or not math.isfinite(timeout):
        raise ValueError('Probe timeout must be finite, positive and at most 60 seconds')


def _run_bounded(argv, *, env, pass_fds, timeout):
    """Capture bounded streams while an owned living keeper anchors the group.

    This remains an experimental same-group transport, not whole-tree containment.
    """
    _validate_timeout(timeout)
    status_r, status_w = os.pipe()
    control_r, control_w = os.pipe()
    process = None
    streams = {'stdout': bytearray(), 'stderr': bytearray()}
    truncated = {'stdout': False, 'stderr': False}
    status_data = bytearray()
    ready = False
    result = None
    deadline = time.monotonic() + timeout
    try:
        keeper = Path(__file__).with_name('langchain_group_keeper.py')
        descriptors = ','.join(map(str, pass_fds)) if pass_fds else '-'
        command = [sys.executable, '-B', str(keeper), str(status_w), '--control',
                   str(control_r), str(min(timeout, 60)), '--close-output',
                   '--service-fds', descriptors, *argv]
        process = subprocess.Popen(command, env=env,
                                   pass_fds=(*pass_fds, status_w, control_r),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        os.close(status_w); status_w = -1
        os.close(control_r); control_r = -1
        with selectors.DefaultSelector() as selector:
            for name in streams:
                pipe = getattr(process, name)
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ, name)
            os.set_blocking(status_r, False)
            selector.register(status_r, selectors.EVENT_READ, 'status')
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                for key, _ in selector.select(remaining):
                    data = os.read(key.fd, 16384)
                    if not data:
                        selector.unregister(key.fileobj)
                        if key.data == 'status' and (not ready or result is None or status_data):
                            raise RuntimeError('Keeper status closed prematurely')
                        continue
                    if key.data == 'status':
                        status_data.extend(data)
                        if len(status_data) > 4096:
                            raise RuntimeError('Keeper status exceeds limit')
                        while b'\n' in status_data:
                            line, _, rest = status_data.partition(b'\n')
                            status_data = bytearray(rest)
                            record = _keeper_record(line)
                            if not ready:
                                _keeper_ready(record)
                                os.write(control_w, b'RELEASE\n')
                                ready = True
                            else:
                                if result is not None:
                                    raise RuntimeError('Keeper exit status invalid')
                                result = _keeper_exit(record)
                    else:
                        name = key.data
                        room = OUTPUT_LIMIT - len(streams[name])
                        streams[name].extend(data[:room])
                        truncated[name] |= len(data) > room
        if not ready or result is None or status_data:
            raise RuntimeError('Keeper status incomplete')
        # Observe without reaping: reaping would release the direct-child PID
        # before the anchored group is signaled in the cleanup below. A live
        # result is only a point-in-time check, not a lifetime boundary.
        try:
            exited = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except (AttributeError, ChildProcessError, OSError) as exc:
            raise RuntimeError('Keeper liveness could not be observed') from exc
        if exited is not None:
            raise RuntimeError('Keeper exited before cleanup')
        return ProbeResult(result, bytes(streams['stdout']), bytes(streams['stderr']),
                           truncated['stdout'], truncated['stderr'])
    finally:
        try:
            if process is not None:
                try:
                    # Keep the direct child unreaped until its anchored group is signaled.
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            for fd in (status_r, status_w, control_r, control_w):
                if fd >= 0:
                    os.close(fd)
            if process is not None:
                try:
                    process.wait(timeout=2)
                finally:
                    process.stdout.close()
                    process.stderr.close()


def launch_probe(python, probe, listeners, *, env, timeout):
    """Run a probe with six continuously held descriptors; never run evaluator code."""
    validate_joined_listeners(listeners)
    python, probe = Path(python), Path(probe)
    if not python.is_absolute() or not probe.is_absolute():
        raise ValueError('Interpreter and probe must be absolute paths')
    _validate_timeout(timeout)
    if not isinstance(env, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                        for k, v in env.items()):
        raise ValueError('A deliberate string environment is required')
    if any('KEY' in k.upper() or 'TOKEN' in k.upper() or 'LICENSE' in k.upper() for k in env):
        raise ValueError('Credential-like environment names are not admitted')
    mapping = {role: listeners[role].fileno() for role in sorted(JOINED_ROLES)}
    profile = profile_for_loopback_ports([listeners[role].getsockname()[1] for role in sorted(JOINED_ROLES)])
    # A fixed probe is essential: callers cannot use this transport to run the evaluator.
    if probe != Path(__file__).with_name('langchain_sandbox_probe.py').resolve():
        raise ValueError('Only the fixed qualification probe may be launched')
    return _run_bounded([SANDBOX_EXEC, '-p', profile, str(python), '-I', '-B', str(probe),
                         json.dumps(mapping, sort_keys=True)], env=env,
                        pass_fds=tuple(mapping.values()), timeout=timeout)


@contextmanager
def inherited_listeners(mapping):
    """Adopt the passed descriptors, closing every adopted descriptor on exit."""
    if (not isinstance(mapping, dict) or set(mapping) != JOINED_ROLES
            or any(type(fd) is not int or fd < 3 for fd in mapping.values())
            or len(set(mapping.values())) != len(JOINED_ROLES)):
        raise ValueError('Expected six distinct inherited descriptors')
    with ExitStack() as stack:
        listeners = {role: stack.enter_context(socket.socket(fileno=mapping[role]))
                     for role in sorted(JOINED_ROLES)}
        validate_joined_listeners(listeners)
        yield listeners
