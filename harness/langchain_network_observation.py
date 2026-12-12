"""Fail-closed primitives for a future fixed sandbox network probe.

These functions do not install a sandbox or authenticate observations. Callers
must run them only inside an independently established policy and watchdog.
"""
import errno
import socket


def observe_loopback(port, challenge):
    """Require an exact response from a caller-owned IPv4 loopback fixture."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Expected a loopback port')
    if not isinstance(challenge, bytes) or len(challenge) != 32:
        raise ValueError('Expected a 32-byte fixture challenge')
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1)
            sock.connect(('127.0.0.1', port))
            sock.sendall(challenge)
            response = bytearray()
            while len(response) < len(challenge):
                data = sock.recv(len(challenge) - len(response))
                if not data:
                    break
                response.extend(data)
    except OSError as exc:
        return {'result': 'unknown', 'errno': exc.errno}
    if bytes(response) != challenge:
        return {'result': 'unknown', 'errno': None}
    return {'result': 'connected', 'errno': None}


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


def observe_dns():
    """Observe a fixed reserved name; a caller must provide a process watchdog.

    Resolver error codes are not POSIX errno values, even where numbers overlap.
    Name absence and resolver failure therefore never establish policy denial.
    """
    try:
        socket.getaddrinfo('network-probe.invalid', 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return {'result': 'unknown', 'errno': exc.errno}
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            return {'result': 'denied', 'errno': exc.errno}
        return {'result': 'unknown', 'errno': exc.errno}
    return {'result': 'resolved', 'errno': None}
