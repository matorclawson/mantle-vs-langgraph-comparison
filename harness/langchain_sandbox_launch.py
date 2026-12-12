"""Start a qualification process with the reserved sockets under sandbox-exec.

This is transport only: a successful launch is not sandbox qualification and
this module deliberately provides no entry point for the joined evaluator.
"""
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from langchain_sandbox_profile import profile_for_loopback_ports
from reserved_listener import JOINED_ROLES, validate_joined_listeners

SANDBOX_EXEC = '/usr/bin/sandbox-exec'
OUTPUT_LIMIT = 65536


@dataclass(frozen=True)
class ProbeResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool


def _run_bounded(argv, *, env, pass_fds, timeout):
    """Capture bounded streams and terminate the owned group on every exit."""
    if any(not hasattr(os, name) for name in ('waitid', 'P_PID', 'WEXITED', 'WNOHANG', 'WNOWAIT', 'CLD_EXITED')):
        raise RuntimeError('Non-reaping child observation is unavailable')
    process = subprocess.Popen(argv, env=env, pass_fds=pass_fds, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    streams = {'stdout': bytearray(), 'stderr': bytearray()}
    truncated = {'stdout': False, 'stderr': False}
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            for name in streams:
                pipe = getattr(process, name)
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ, name)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                for key, _ in selector.select(remaining):
                    data = os.read(key.fileobj.fileno(), 16384)
                    if not data:
                        selector.unregister(key.fileobj)
                        continue
                    name = key.data
                    room = OUTPUT_LIMIT - len(streams[name])
                    streams[name].extend(data[:room])
                    truncated[name] |= len(data) > room
            while True:
                status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if status is not None:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                time.sleep(min(.02, remaining))
        returncode = status.si_status if status.si_code == os.CLD_EXITED else -status.si_status
        return ProbeResult(returncode, bytes(streams['stdout']), bytes(streams['stderr']),
                           truncated['stdout'], truncated['stderr'])
    finally:
        try:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        finally:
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
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('Probe timeout must be positive and at most 60 seconds')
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
