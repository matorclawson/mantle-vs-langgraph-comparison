import errno
import json
import unittest

from langchain_sandbox_evidence import validate_chain_result, validate_observations, validate_probe_result
from langchain_sandbox_launch import ProbeResult


def complete():
    return [{'interpreter': p, 'depth': d, 'kind': k,
             'result': 'connected' if k == 'loopback' else 'denied',
             'errno': None if k == 'loopback' else errno.EPERM}
            for p in ('/eval/python', '/worker/python') for d in (0, 1, 2)
            for k in ('loopback', 'ipv4', 'ipv6', 'dns')]


class EvidenceTests(unittest.TestCase):
    def test_chain_requires_exact_ordered_terminated_stages(self):
        stages = [[row for row in complete() if row['interpreter'] == '/eval/python' and row['depth'] == depth]
                  for depth in range(3)]
        lines = [json.dumps(stage).encode() + b'\n' for stage in stages]
        def result(data):
            return ProbeResult(0, data, b'', False, False)
        validate_chain_result(result(b''.join(lines)), '/eval/python')
        for payload in (b''.join(lines[:-1]), b''.join(lines)[:-1],
                        b''.join(reversed(lines)), b''.join(lines + [lines[-1]]),
                        lines[0].replace(b'"depth": 0', b'"depth": 0, "depth": 0', 1)
                        + b''.join(lines[1:]), b''.join(lines) + b' ' * 65536):
            with self.subTest(length=len(payload)), self.assertRaises(ValueError):
                validate_chain_result(result(payload), '/eval/python')
        with self.assertRaises(ValueError):
            validate_chain_result(ProbeResult(1, b''.join(lines), b'', False, False), '/eval/python')

    def test_complete_matrix(self):
        validate_observations(complete(), ['/eval/python', '/worker/python'])

    def test_missing_duplicate_or_ambiguous_failure_is_rejected(self):
        for mutate in ('missing', 'duplicate', 'timeout', 'false_errno', 'loopback', 'depth'):
            records = complete()
            if mutate == 'missing': records.pop()
            if mutate == 'duplicate': records.append(records[0].copy())
            if mutate == 'timeout': records[1]['errno'] = errno.ETIMEDOUT
            if mutate == 'false_errno': records[1]['errno'] = True
            if mutate == 'loopback': records[0]['result'] = 'denied'
            if mutate == 'depth': records[0]['depth'] = False
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                validate_observations(records, ['/eval/python', '/worker/python'])

    def test_transport_failures_cannot_pass_as_observations(self):
        payload = json.dumps({'observations': complete()}).encode()
        validate_probe_result(ProbeResult(0, payload, b'', False, False), ['/eval/python', '/worker/python'])
        for result in (ProbeResult(1, payload, b'', False, False),
                       ProbeResult(0, payload, b'', True, False),
                       ProbeResult(0, payload, b'', False, True),
                       ProbeResult(0, payload, b'error', False, False),
                       ProbeResult(0, b'{', b'', False, False),
                       ProbeResult(0, b'{}', b'', False, False)):
            with self.subTest(result=result), self.assertRaises(ValueError):
                validate_probe_result(result, ['/eval/python', '/worker/python'])

    def test_ambiguous_json_and_oversized_output_are_rejected(self):
        payload = json.dumps({'observations': complete()}).encode()
        duplicate_root = b'{"observations":[],"observations":' + json.dumps(complete()).encode() + b'}'
        duplicate_record = payload.replace(b'"depth": 0', b'"depth": 1, "depth": 0', 1)
        for data in (duplicate_root, duplicate_record, payload + b' ' * 65536):
            with self.subTest(data_length=len(data)), self.assertRaises(ValueError):
                validate_probe_result(ProbeResult(0, data, b'', False, False),
                                      ['/eval/python', '/worker/python'])

    def test_non_scalar_identity_is_rejected(self):
        for field in ('interpreter', 'depth', 'kind'):
            records = complete()
            records[0][field] = []
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_observations(records, ['/eval/python', '/worker/python'])


if __name__ == '__main__':
    unittest.main()
