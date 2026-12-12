"""Fail-closed primitives for a future fixed sandbox network probe.

These functions do not install a sandbox or authenticate observations. Callers
must run them only inside an independently established policy and watchdog.
"""
import errno
import socket


def observe_connect(family, address):
    """Classify a bounded numeric connect without treating routing errors as denial."""
    if (family, address) not in (
        (socket.AF_INET, ('192.0.2.1', 443)),
        (socket.AF_INET6, ('2001:db8::1', 443)),
    ):
        raise ValueError('Only fixed documentation addresses are supported')
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(1)
            sock.connect(address)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            return {'result': 'denied', 'errno': exc.errno}
        return {'result': 'unknown', 'errno': exc.errno}
    return {'result': 'connected', 'errno': None}
