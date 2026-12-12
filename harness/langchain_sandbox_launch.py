"""Start a qualification process with the reserved sockets under sandbox-exec.

This is transport only: a successful launch is not sandbox qualification and
this module deliberately provides no entry point for the joined evaluator.
"""
import json
from pathlib import Path
import socket
import subprocess
from contextlib import ExitStack, contextmanager

from langchain_sandbox_profile import profile_for_loopback_ports
from reserved_listener import JOINED_ROLES, validate_joined_listeners

SANDBOX_EXEC = '/usr/bin/sandbox-exec'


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
    return subprocess.run([SANDBOX_EXEC, '-p', profile, str(python), '-I', '-B', str(probe),
                           json.dumps(mapping, sort_keys=True)], env=env,
                          pass_fds=tuple(mapping.values()), capture_output=True,
                          timeout=timeout, check=False, start_new_session=True)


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
