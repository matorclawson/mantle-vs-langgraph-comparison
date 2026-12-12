"""One fixed network observation stage, not a launcher or admission check.

DNS can block: never invoke this stage without a qualified external watchdog
and inherited network and process containment. No evaluator entry point exists.
"""
import os
import socket

from langchain_network_observation import observe_connect, observe_dns, observe_loopback


def observe_stage(interpreter, depth, port, challenge):
    """Collect the fixed four outcomes for one claimed interpreter and depth."""
    if not isinstance(interpreter, str) or not os.path.isabs(interpreter):
        raise ValueError('Expected an absolute interpreter path')
    if type(depth) is not int or depth not in (0, 1, 2):
        raise ValueError('Expected depth 0, 1 or 2')
    # Validate both parameters before any network operation.
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Expected a loopback port')
    if not isinstance(challenge, bytes) or len(challenge) != 32:
        raise ValueError('Expected a 32-byte fixture challenge')
    outcomes = (
        ('loopback', observe_loopback(port, challenge)),
        ('ipv4', observe_connect(socket.AF_INET, ('192.0.2.1', 443))),
        ('ipv6', observe_connect(socket.AF_INET6, ('2001:db8::1', 443))),
        ('dns', observe_dns()),
    )
    return [{'interpreter': interpreter, 'depth': depth, 'kind': kind, **result}
            for kind, result in outcomes]
