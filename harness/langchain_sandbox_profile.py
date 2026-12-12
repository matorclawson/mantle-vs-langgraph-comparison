"""Build a narrow macOS network profile; target-host qualification is mandatory.

Generating a profile does not establish or verify a sandbox. This module does
not start the joined evaluator or any process.
"""


def profile_for_loopback_ports(ports):
    """Deny outbound connections except to explicitly supplied loopback ports."""
    ports = tuple(ports)
    if not ports or any(type(port) is not int or not 1 <= port <= 65535 for port in ports):
        raise ValueError('Expected one or more integer ports from 1 to 65535')
    if len(ports) != len(set(ports)):
        raise ValueError('Duplicate fixture port')
    permissions = ' '.join(
        f'(allow network-outbound (remote ip "localhost:{port}"))'
        for port in sorted(ports)
    )
    return f'(version 1) (allow default) (deny network-outbound) {permissions}'
