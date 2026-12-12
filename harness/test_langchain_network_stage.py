import errno
import unittest
from unittest.mock import patch

from langchain_network_stage import observe_stage


class NetworkStageTests(unittest.TestCase):
    def test_fixed_matrix_preserves_unknown_and_identity(self):
        with patch('langchain_network_stage.observe_loopback', return_value={'result': 'connected', 'errno': None}), \
             patch('langchain_network_stage.observe_connect', side_effect=[{'result': 'denied', 'errno': errno.EPERM}, {'result': 'unknown', 'errno': errno.ENETUNREACH}]) as numeric, \
             patch('langchain_network_stage.observe_dns', return_value={'result': 'unknown', 'errno': None}):
            rows = observe_stage('/pinned/python', 1, 12345, b'x' * 32)
        self.assertEqual([row['kind'] for row in rows], ['loopback', 'ipv4', 'ipv6', 'dns'])
        self.assertTrue(all(row['interpreter'] == '/pinned/python' and row['depth'] == 1 for row in rows))
        self.assertEqual([row['result'] for row in rows], ['connected', 'denied', 'unknown', 'unknown'])
        self.assertEqual(numeric.call_count, 2)

    def test_rejects_invalid_input_before_network(self):
        with patch('langchain_network_stage.observe_loopback') as loopback:
            for args in (('relative', 0, 123, b'x' * 32), ('/p', True, 123, b'x' * 32),
                         ('/p', 0, 0, b'x' * 32), ('/p', 0, 123, b'x')):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    observe_stage(*args)
            loopback.assert_not_called()
