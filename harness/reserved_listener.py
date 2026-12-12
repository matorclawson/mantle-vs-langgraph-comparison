"""Own a duplicate of a caller-reserved loopback socket for a child service."""
from contextlib import contextmanager
import socket


@contextmanager
def service_listener(reserved=None):
    if reserved is None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(('127.0.0.1', 0))
        except BaseException:
            listener.close()
            raise
    else:
        if (not isinstance(reserved, socket.socket) or reserved.family != socket.AF_INET
                or reserved.type != socket.SOCK_STREAM
                or reserved.getsockname()[0] != '127.0.0.1'
                or reserved.getsockname()[1] == 0):
            raise ValueError('Expected a bound IPv4 loopback stream socket')
        listener = reserved.dup()
    with listener:
        listener.listen()
        yield listener
