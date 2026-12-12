import http.client
import json
import socket
import unittest
from fixture_gateway import fixture_gateway


class GatewayTests(unittest.TestCase):
    def test_prebound_listener_retains_reservation(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            reserved = listener.getsockname()[1]
            key = 'x' * 32
            with fixture_gateway(key, lambda *_: {'ok': True}, listener=listener) as port:
                self.assertEqual(port, reserved)
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                conn.request('POST', '/v1/responses', '{}', {'Authorization': 'Bearer ' + key})
                response = conn.getresponse()
                self.assertEqual(json.loads(response.read()), {'ok': True})
                conn.close()
            self.assertEqual(listener.getsockname()[1], reserved)

    def test_nonloopback_and_unbound_are_rejected(self):
        for host in (None, '0.0.0.0'):
            with self.subTest(host=host), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                if host is not None:
                    listener.bind((host, 0))
                with self.assertRaises(ValueError):
                    with fixture_gateway('x' * 32, lambda *_: {}, listener=listener):
                        self.fail('invalid listener accepted')

    def test_routes_and_capability(self):
        seen = []
        def reply(path, payload):
            seen.append((path, payload))
            return {'fixture': path}
        key = 'x' * 32
        with fixture_gateway(key, reply) as port:
            for path in ('/v1/responses', '/v1/chat/completions', '/v1/embeddings'):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                conn.request('POST', path, '{}', {'Authorization': 'Bearer ' + key})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())['fixture'], path)
                conn.close()
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
            conn.request('POST', '/v1/responses', '{}', {'Authorization': 'Bearer wrong'})
            response = conn.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
            conn.close()
        self.assertEqual(len(seen), 3)
