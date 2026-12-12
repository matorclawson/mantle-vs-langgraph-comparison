"""Check routing reaches the original stock entry and is restored on failure."""
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
import unittest

from langchain_joined_fixture import scripted_scorer_routes


class RoutingTest(unittest.TestCase):
    def test_routes_clients_and_restores_entry_point(self):
        seen = []
        async def stock(**kwargs):
            seen.append(kwargs)
            return 'stock result'
        @contextmanager
        def meter(simulator, judge, binding):
            self.assertEqual((simulator, judge, binding), ('sim', 'judge', 'binding'))
            try:
                yield 'routed sim', 'routed judge'
            finally:
                seen.append('closed')
        module = SimpleNamespace(run_scenarios=stock)
        with scripted_scorer_routes(module, 'binding', meter=meter) as calls:
            result = asyncio.run(module.run_scenarios(simulation_llm_client='sim',
                                  eval_llm_client='judge', scenario='original'))
            self.assertEqual(result, 'stock result')
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                asyncio.run(module.run_scenarios())
        self.assertEqual(calls, [True])
        self.assertEqual(seen, [{'simulation_llm_client': 'routed sim',
                                 'eval_llm_client': 'routed judge', 'scenario': 'original'}, 'closed'])
        self.assertIs(module.run_scenarios, stock)

    def test_restores_after_stock_error(self):
        async def stock(**kwargs):
            raise RuntimeError('stock failure')
        @contextmanager
        def meter(simulator, judge, binding):
            yield simulator, judge
        module = SimpleNamespace(run_scenarios=stock)
        with self.assertRaisesRegex(RuntimeError, 'stock failure'):
            with scripted_scorer_routes(module, None, meter=meter):
                asyncio.run(module.run_scenarios(simulation_llm_client='sim', eval_llm_client='judge'))
        self.assertIs(module.run_scenarios, stock)
