import errno
import unittest

from langchain_sandbox_evidence import validate_observations


def complete():
    return [{'interpreter': p, 'depth': d, 'kind': k,
             'result': 'connected' if k == 'loopback' else 'denied',
             'errno': None if k == 'loopback' else errno.EPERM}
            for p in ('/eval/python', '/worker/python') for d in (0, 1, 2)
            for k in ('loopback', 'ipv4', 'ipv6', 'dns')]


class EvidenceTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
