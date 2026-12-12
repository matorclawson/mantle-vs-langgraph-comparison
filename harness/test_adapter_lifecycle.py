import asyncio
from contextlib import contextmanager
from pathlib import Path
import unittest

from adapter_lifecycle import run_worker_evaluation

ROOT = Path(__file__).resolve().parents[1]
ROUTES = {'agent': (21001, 'a' * 32), 'retrieval': (21002, 'b' * 32),
          'mcp': (21003, 'c' * 32)}


class LifecycleTests(unittest.TestCase):
    def test_reserved_worker_listener_reaches_supervisor(self):
        sentinel = object()
        seen = []
        @contextmanager
        def worker(argv, binding, **kwargs):
            seen.append(kwargs['listener'])
            yield 12345, {'state': 'ready'}
        async def evaluate(*args):
            pass
        asyncio.run(run_worker_evaluation('langchain', worker_argv=['worker'], worker_env={},
            root=ROOT, project=ROOT, timestamp='fixture', runs=1, routes=ROUTES,
            scratch=ROOT, tokenizer_cache=ROOT, max_conversations=1,
            record_shutdown=lambda _: None, evaluate=evaluate, worker=worker,
            worker_listener=sentinel))
        self.assertEqual(seen, [sentinel])

    def test_worker_evaluator_and_shutdown_order(self):
        events = []
        @contextmanager
        def worker(argv, binding, **kwargs):
            events.append(('start', binding['gateway_port']))
            try:
                yield 12345, {'state': 'ready'}
            finally:
                events.append(('stop',))
                kwargs['on_stopped']({'state': 'stopped'})
        async def evaluate(framework, project, url, timestamp, runs):
            events.append(('evaluate', framework, url, runs))
        async def run():
            await run_worker_evaluation('langchain', worker_argv=['worker'], worker_env={},
                root=ROOT, project=ROOT, timestamp='fixture', runs=1, routes=ROUTES,
                scratch=ROOT, tokenizer_cache=ROOT, max_conversations=1,
                record_shutdown=lambda record: events.append(('record', record['state'])),
                evaluate=evaluate, worker=worker)
        asyncio.run(run())
        self.assertEqual(events, [('start', 21001), ('evaluate', 'langchain',
                          'http://127.0.0.1:12345', 1), ('stop',), ('record', 'stopped')])

    def test_credentials_never_reach_worker(self):
        with self.assertRaisesRegex(ValueError, 'credentials'):
            asyncio.run(run_worker_evaluation('langchain', worker_argv=['worker'],
                worker_env={'OPENAI_API_KEY': 'fixture'}, root=ROOT, project=ROOT,
                timestamp='fixture', runs=1, routes=ROUTES, scratch=ROOT,
                tokenizer_cache=ROOT, max_conversations=1, record_shutdown=lambda _: None))


if __name__ == '__main__':
    unittest.main()
