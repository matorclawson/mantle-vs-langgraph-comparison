"""Owned, separate loopback simulator and judge routes for a scripted control."""
from contextlib import contextmanager
from secrets import token_hex

from fixture_gateway import fixture_gateway
from langchain_scorer_fixture import ScorerFixture


@contextmanager
def scorer_gateways(construction_key):
    if not isinstance(construction_key, str) or not construction_key:
        raise ValueError('Expected a nonempty synthetic construction key')
    fixture = ScorerFixture()
    simulator_key, judge_key = token_hex(24), token_hex(24)
    if simulator_key == judge_key:
        raise RuntimeError('Scorer capabilities must differ')
    with fixture_gateway(simulator_key, fixture.responder('simulator')) as simulator_port:
        with fixture_gateway(judge_key, fixture.responder('judge')) as judge_port:
            if simulator_port == judge_port:
                raise RuntimeError('Scorer listeners must differ')
            binding = {
                'simulator': (f'http://127.0.0.1:{simulator_port}/v1', simulator_key, construction_key),
                'judge': (f'http://127.0.0.1:{judge_port}/v1', judge_key, construction_key),
            }
            yield fixture, binding
