import socket
import unittest
from contextlib import ExitStack

from reserved_listener import JOINED_ROLES, validate_joined_listeners, service_listener, reserve_joined_listeners
from langchain_sandbox_profile import profile_for_loopback_ports


class ListenerValidationTests(unittest.TestCase):
    def test_reservations_bind_profile_and_close_after_failure(self):
        held = None
        with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
            with reserve_joined_listeners() as listeners:
                held = list(listeners.values())
                ports = [sock.getsockname()[1] for sock in held]
                self.assertEqual(len(set(ports)), 6)
                profile = profile_for_loopback_ports(ports)
                for port in ports:
                    self.assertIn(f'localhost:{port}', profile)
                    with socket.socket() as competing:
                        with self.assertRaises(OSError):
                            competing.bind(('127.0.0.1', port))
                raise RuntimeError('fixture failure')
        self.assertTrue(all(sock.fileno() == -1 for sock in held))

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
