import socket
import unittest
from contextlib import ExitStack

from reserved_listener import JOINED_ROLES, validate_joined_listeners, service_listener


class ListenerValidationTests(unittest.TestCase):
    def test_six_bound_ports_and_rejections(self):
        with ExitStack() as stack:
            listeners = {}
            for role in JOINED_ROLES:
                sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                sock.bind(('127.0.0.1', 0))
                listeners[role] = sock
            validate_joined_listeners(listeners)
            with self.assertRaises(ValueError):
                validate_joined_listeners({})
            duplicate = dict(listeners)
            duplicate['worker'] = duplicate['mcp']
            with self.assertRaises(ValueError):
                validate_joined_listeners(duplicate)
            for kind in ('unbound', 'wildcard', 'datagram', 'closed'):
                with self.subTest(kind=kind):
                    sock = stack.enter_context(socket.socket(socket.AF_INET,
                        socket.SOCK_DGRAM if kind == 'datagram' else socket.SOCK_STREAM))
                    if kind in ('wildcard', 'closed'):
                        sock.bind(('0.0.0.0' if kind == 'wildcard' else '127.0.0.1', 0))
                    if kind == 'closed':
                        sock.close()
                    invalid = dict(listeners, worker=sock)
                    with self.assertRaises(ValueError):
                        validate_joined_listeners(invalid)
                    if kind != 'closed':
                        with self.assertRaises(ValueError):
                            with service_listener(sock):
                                self.fail('invalid socket accepted')


if __name__ == '__main__':
    unittest.main()
