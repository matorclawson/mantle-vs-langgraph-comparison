import asyncio
import errno
import socket
import unittest
import threading
from unittest.mock import MagicMock, patch

from langchain_network_observation import observe_connect, observe_dns, observe_loopback


class ConnectObservationTests(unittest.TestCase):
    def test_loopback_trickle_cannot_reset_deadline(self):
        sock = MagicMock()
        connection = sock.__enter__.return_value
        connection.recv.return_value = b'x'
        with patch('langchain_network_observation.socket.socket', return_value=sock), \
             patch('langchain_network_observation.time.monotonic', side_effect=[0, 0, .1, .2, .8, 1.01]):
            self.assertEqual(observe_loopback(12345, b'x' * 32)['result'], 'unknown')
        self.assertEqual(connection.recv.call_count, 2)

    def test_loopback_requires_fixture_echo(self):
        challenge = b'x' * 32
        for reply in (challenge, b'wrong'):
            with self.subTest(reply=reply), socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen(1)
                listener.settimeout(2)
                def serve():
                    with listener.accept()[0] as connection:
                        connection.settimeout(2)
                        received = bytearray()
                        while len(received) < len(challenge):
                            part = connection.recv(len(challenge) - len(received))
                            if not part:
                                break
                            received.extend(part)
                        connection.sendall(reply)
                thread = threading.Thread(target=serve)
                thread.start()
                result = observe_loopback(listener.getsockname()[1], challenge)
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(result['result'], 'connected' if reply == challenge else 'unknown')
        with self.assertRaises(ValueError):
            observe_loopback(True, challenge)

    def test_only_permission_errors_prove_denial(self):
        for error, expected in ((errno.EPERM, 'denied'), (errno.EACCES, 'denied'),
                                (errno.ENETUNREACH, 'unknown'), (errno.ETIMEDOUT, 'unknown'),
                                (None, 'unknown')):
            sock = MagicMock()
            sock.__enter__.return_value.connect.side_effect = OSError(error, 'failure')
            with self.subTest(error=error), patch('langchain_network_observation.socket.socket', return_value=sock):
                self.assertEqual(observe_connect(socket.AF_INET, ('192.0.2.1', 443)),
                                 {'result': expected, 'errno': error})
                sock.__enter__.return_value.settimeout.assert_called_once_with(1)

    def test_success_and_fixed_destination(self):
        with patch('langchain_network_observation.socket.socket'):
            self.assertEqual(observe_connect(socket.AF_INET6, ('2001:db8::1', 443)),
                             {'result': 'connected', 'errno': None})
            with self.assertRaises(ValueError):
                observe_connect(socket.AF_INET, ('8.8.8.8', 443))

    def test_dns_resolver_codes_never_masquerade_as_errno(self):
        # Some systems use overlapping numeric values for EAI and POSIX codes.
        for error, expected in ((socket.gaierror(errno.EPERM, 'resolver'), 'unknown'),
                                (OSError(errno.EPERM, 'permission'), 'denied'),
                                (OSError(errno.ETIMEDOUT, 'timeout'), 'unknown')):
            with self.subTest(error=error), patch('langchain_network_observation.socket.getaddrinfo', side_effect=error):
                self.assertEqual(observe_dns(), {'result': expected, 'errno': error.errno})
        with patch('langchain_network_observation.socket.getaddrinfo', return_value=[]):
            self.assertEqual(observe_dns(), {'result': 'resolved', 'errno': None})


class ExecutorLifetimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelling_future_does_not_finish_running_executor_call(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()
        released = []

        def blocking_call():
            loop.call_soon_threadsafe(started.set)
            try:
                released.append(release.wait(timeout=3))
            finally:
                finished.set()

        future = loop.run_in_executor(None, blocking_call)
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            future.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await future
            self.assertFalse(finished.is_set())
        finally:
            release.set()
            self.assertTrue(await asyncio.to_thread(finished.wait, 2))
        self.assertEqual(released, [True])

    async def test_executor_shutdown_waits_for_cancelled_running_call(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()
        released = []

        def blocking_call():
            loop.call_soon_threadsafe(started.set)
            try:
                released.append(release.wait(timeout=3))
            finally:
                finished.set()

        future = loop.run_in_executor(None, blocking_call)
        shutdown = None
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            future.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await future
            shutdown = asyncio.create_task(loop.shutdown_default_executor())
            await asyncio.sleep(.05)
            self.assertFalse(shutdown.done())
            self.assertFalse(finished.is_set())
        finally:
            release.set()
            if shutdown is not None:
                await asyncio.wait_for(shutdown, timeout=2)
        self.assertTrue(finished.is_set())
        self.assertEqual(released, [True])
