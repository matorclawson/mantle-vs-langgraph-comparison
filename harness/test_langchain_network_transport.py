import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from langchain_network_transport import collect_chain
from langchain_sandbox_launch import ProbeResult, SANDBOX_EXEC
from test_langchain_sandbox_evidence import complete


def result():
    rows = [r for r in complete() if r['interpreter'] == '/eval/python']
    lines = [json.dumps([r for r in rows if r['depth'] == depth]).encode() + b'\n'
             for depth in range(3)]
    return ProbeResult(0, b''.join(lines), b'', False, False)


class NetworkTransportTests(unittest.TestCase):
    def test_only_fixed_command_is_passed_to_external_transport(self):
        transport = Mock(return_value=result())
        response = collect_chain('/eval/python', 1234, b'x' * 32, env={'PATH': '/bin'},
                                 timeout=5, transport=transport)
        self.assertEqual(response, result())
        command = transport.call_args.args[0]
        self.assertEqual(command[:2], [SANDBOX_EXEC, '-p'])
        self.assertIn('localhost:1234', command[2])
        self.assertEqual(command[3:], ['/eval/python', '-I', '-B',
                         str(Path(__file__).with_name('langchain_network_chain.py').resolve()),
                         '0', '1234', (b'x' * 32).hex()])
        self.assertEqual(transport.call_args.kwargs, {'env': {'PATH': '/bin'}, 'pass_fds': (), 'timeout': 5})

    def test_transport_failure_and_invalid_inputs_are_refused(self):
        transport = Mock(return_value=ProbeResult(0, b'', b'', False, False))
        with self.assertRaises(ValueError):
            collect_chain('/eval/python', 1234, b'x' * 32, env={}, timeout=5, transport=transport)
        for args in (('relative', 1234, b'x' * 32, {}, 5),
                     ('/eval/python', 0, b'x' * 32, {}, 5),
                     ('/eval/python', 1234, b'x', {}, 5),
                     ('/eval/python', 1234, b'x' * 32, {'API_KEY': 'x'}, 5),
                     ('/eval/python', 1234, b'x' * 32, {}, float('nan'))):
            unused = Mock()
            with self.subTest(args=args), self.assertRaises(ValueError):
                collect_chain(*args[:3], env=args[3], timeout=args[4], transport=unused)
            unused.assert_not_called()
