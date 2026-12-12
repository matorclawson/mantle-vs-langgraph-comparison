"""Fail-closed validation of network probe observations, not a sandbox itself."""
import errno


def validate_observations(records, interpreters):
    """Require complete, unique denial and loopback observations at every depth.

    A caller must also bind records to a trusted probe, profile and process tree;
    this function alone cannot authenticate observations or admit the evaluator.
    """
    if (not isinstance(interpreters, (tuple, list)) or not interpreters
            or any(not isinstance(p, str) or not p.startswith('/') for p in interpreters)
            or len(set(interpreters)) != len(interpreters)):
        raise ValueError('Expected distinct absolute interpreter paths')
    if not isinstance(records, list):
        raise ValueError('Expected a complete observation list')
    expected = {(p, depth, kind) for p in interpreters for depth in (0, 1, 2)
                for kind in ('loopback', 'ipv4', 'ipv6', 'dns')}
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {'interpreter', 'depth', 'kind', 'result', 'errno'}:
            raise ValueError('Invalid observation fields')
        key = (record['interpreter'], record['depth'], record['kind'])
        if type(record['depth']) is not int or key not in expected or key in seen:
            raise ValueError('Unexpected or duplicate observation')
        seen.add(key)
        if record['kind'] == 'loopback':
            if record['result'] != 'connected' or record['errno'] is not None:
                raise ValueError('Loopback did not connect')
        elif record['result'] != 'denied' or type(record['errno']) is not int or record['errno'] not in (errno.EPERM, errno.EACCES):
            raise ValueError('Network denial was not established')
    if seen != expected:
        raise ValueError('Missing observations')
