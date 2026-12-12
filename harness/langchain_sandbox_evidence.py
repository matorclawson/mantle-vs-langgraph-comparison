"""Fail-closed validation of network probe observations, not a sandbox itself."""
import errno
import json

MAX_PROBE_OUTPUT = 65536


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def validate_chain_result(result, interpreter):
    """Validate three bounded JSON lines from one claimed exec chain.

    This checks framing and values only. It cannot authenticate any process,
    install a watchdog, prove teardown or authorize evaluator execution.
    """
    if (type(result.returncode) is not int or result.returncode != 0
            or result.stdout_truncated is not False or result.stderr_truncated is not False
            or result.stderr != b'' or not isinstance(result.stdout, bytes)
            or len(result.stdout) > MAX_PROBE_OUTPUT):
        raise ValueError('Chain transport failed or produced incomplete output')
    lines = result.stdout.splitlines(keepends=True)
    if len(lines) != 3 or any(not line.endswith(b'\n') for line in lines):
        raise ValueError('Expected exactly three terminated stage records')
    observations = []
    for depth, line in enumerate(lines):
        try:
            rows = json.loads(line, object_pairs_hook=_unique_object)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('Invalid stage output') from exc
        if (not isinstance(rows, list) or len(rows) != 4
                or any(not isinstance(row, dict) or type(row.get('depth')) is not int
                       or row['depth'] != depth for row in rows)):
            raise ValueError('Invalid stage framing')
        observations.extend(rows)
    validate_observations(observations, [interpreter])


def validate_probe_result(result, interpreters):
    """Reject unsuccessful or truncated transport before checking observations.

    This cannot authenticate a probe or its process tree, and admits no evaluator.
    """
    if (type(result.returncode) is not int or result.returncode != 0
            or result.stdout_truncated is not False or result.stderr_truncated is not False
            or result.stderr != b'' or not isinstance(result.stdout, bytes)
            or len(result.stdout) > MAX_PROBE_OUTPUT):
        raise ValueError('Probe transport failed or produced incomplete output')
    try:
        payload = json.loads(result.stdout, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid probe output') from exc
    if not isinstance(payload, dict) or set(payload) != {'observations'}:
        raise ValueError('Unexpected probe output')
    validate_observations(payload['observations'], interpreters)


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
        if (not isinstance(record['interpreter'], str) or type(record['depth']) is not int
                or not isinstance(record['kind'], str)):
            raise ValueError('Invalid observation identity')
        key = (record['interpreter'], record['depth'], record['kind'])
        if key not in expected or key in seen:
            raise ValueError('Unexpected or duplicate observation')
        seen.add(key)
        if record['kind'] == 'loopback':
            if record['result'] != 'connected' or record['errno'] is not None:
                raise ValueError('Loopback did not connect')
        elif record['result'] != 'denied' or type(record['errno']) is not int or record['errno'] not in (errno.EPERM, errno.EACCES):
            raise ValueError('Network denial was not established')
    if seen != expected:
        raise ValueError('Missing observations')
