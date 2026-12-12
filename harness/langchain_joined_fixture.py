"""Route the stock evaluator's clients to scripted services during a control.

This helper is only for an isolated provider-free test process. It wraps the
stock run_scenarios entry point, leaving its scenario loading and scoring intact.
"""
from contextlib import contextmanager


@contextmanager
def scripted_scorer_routes(evaluate_agent, binding, *, meter=None):
    if meter is None:
        from agents.pipecat.fixture_evaluator import metered_evaluator
        meter = metered_evaluator
    original = evaluate_agent.run_scenarios
    calls = []

    async def routed(*args, **kwargs):
        if calls:
            raise ValueError('Expected exactly one stock evaluator invocation')
        calls.append(True)
        simulator = kwargs['simulation_llm_client']
        judge = kwargs['eval_llm_client']
        with meter(simulator, judge, binding) as (simulator, judge):
            return await original(*args, **{**kwargs, 'simulation_llm_client': simulator,
                                            'eval_llm_client': judge})

    evaluate_agent.run_scenarios = routed
    try:
        yield calls
    finally:
        evaluate_agent.run_scenarios = original
