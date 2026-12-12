"""Wire the fixed chain to an externally supplied transport, not an admission.

No transport is supplied here: none has been qualified for whole-tree lifetime
containment. Never call with a real transport before policy and containment are
independently established. Neither output validation nor this wiring authenticates
the interpreter, process ancestry, network policy or teardown.
"""
import os
from pathlib import Path

from langchain_sandbox_evidence import validate_chain_result
from langchain_sandbox_launch import SANDBOX_EXEC, _run_bounded, _validate_timeout
from langchain_sandbox_profile import profile_for_loopback_ports


def experimental_same_group_watchdog(argv, *, env, pass_fds, timeout):
    """Bound a controlled process while a keeper remains alive.

    This is not a whole-tree boundary: keeper or owner death, session escape,
    and fork/cleanup races are not covered. Do not use it for a real network
    chain without independently qualified lifetime containment and policy.
    """
    return _run_bounded(argv, env=env, pass_fds=pass_fds, timeout=timeout)


def collect_chain(interpreter, port, challenge, *, env, timeout, transport):
    """Request the fixed chain from a caller-owned transport and validate its bytes.

    The transport must impose the deadline and stream caps outside the chain.
    Its result is not evidence of containment or evaluator admission.
    """
    if not isinstance(interpreter, str) or not os.path.isabs(interpreter):
        raise ValueError('Expected an absolute interpreter path')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Expected a loopback port')
    if not isinstance(challenge, bytes) or len(challenge) != 32:
        raise ValueError('Expected a 32-byte challenge')
    if (not isinstance(env, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                         for k, v in env.items())
            or any('KEY' in k.upper() or 'TOKEN' in k.upper() or 'LICENSE' in k.upper() for k in env)):
        raise ValueError('Expected a deliberate credential-free environment')
    if not callable(transport):
        raise ValueError('Expected an external transport')
    _validate_timeout(timeout)
    profile = profile_for_loopback_ports([port])
    script = Path(__file__).with_name('langchain_network_chain.py').resolve()
    command = [SANDBOX_EXEC, '-p', profile, interpreter, '-I', '-B', str(script),
               '0', str(port), challenge.hex()]
    result = transport(command, env=env.copy(), pass_fds=(), timeout=timeout)
    validate_chain_result(result, interpreter)
    return result
