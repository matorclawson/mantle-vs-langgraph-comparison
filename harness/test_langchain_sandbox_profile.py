import unittest

from langchain_sandbox_profile import profile_for_loopback_ports


class SandboxProfileTests(unittest.TestCase):
    def test_exact_allowlist_and_default_deny(self):
        self.assertEqual(
            profile_for_loopback_ports([9001, 81]),
            '(version 1) (allow default) (deny network-outbound) '
            '(allow network-outbound (remote ip "localhost:81")) '
            '(allow network-outbound (remote ip "localhost:9001"))',
        )

    def test_invalid_or_ambiguous_ports_are_rejected(self):
        for ports in ([], [0], [65536], [True], ['80'], [80, 80], ['80")) (allow default']):
            with self.subTest(ports=ports), self.assertRaises(ValueError):
                profile_for_loopback_ports(ports)


if __name__ == '__main__':
    unittest.main()
