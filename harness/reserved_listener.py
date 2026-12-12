"""Own a duplicate of a caller-reserved loopback socket for a child service."""
from contextlib import contextmanager, ExitStack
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


JOINED_ROLES = frozenset({'simulator', 'judge', 'agent', 'retrieval', 'mcp', 'worker'})


def validate_joined_listeners(listeners):
    """Check six distinct live, bound IPv4 loopback stream descriptors."""
    if not isinstance(listeners, dict) or set(listeners) != JOINED_ROLES:
        raise ValueError('Expected all six fixture and service listeners')
    addresses = set()
    for listener in listeners.values():
        if (not isinstance(listener, socket.socket) or listener.family != socket.AF_INET
                or listener.type != socket.SOCK_STREAM):
            raise ValueError('Expected bound IPv4 loopback stream sockets')
        try:
            address = listener.getsockname()
        except OSError as exc:
            raise ValueError('Listener is not open') from exc
        if address[0] != '127.0.0.1' or address[1] == 0:
            raise ValueError('Expected bound IPv4 loopback stream sockets')
        addresses.add(address)
    if len(addresses) != len(JOINED_ROLES):
        raise ValueError('Fixture listener addresses must be distinct')


@contextmanager
def reserve_joined_listeners():
    """Hold six bound sockets until the caller exits, including on failure."""
    with ExitStack() as stack:
        listeners = {}
        for role in sorted(JOINED_ROLES):
            listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            listener.bind(('127.0.0.1', 0))
            listeners[role] = listener
        validate_joined_listeners(listeners)
        yield listeners
