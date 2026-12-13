"""Every adapter's evaluator transport cancels a turn that outlives its reply deadline.

The stock evaluator waits 30 s for a reply and then resends the turn. Before
13 December a turn that ran longer was never cancelled: it kept calling the
model, the resend queued behind it, and its spend went unrecorded. Each
transport now cancels the turn at TURN_DEADLINE_S, fails the conversation with
TurnDeadlineExceeded, and fails the resend at once. CrewAI's SDK call already
in flight cannot be stopped; it drains in the background and shutdown waits for it.
"""
import asyncio
import importlib.util
from pathlib import Path
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
TRANSPORTS = {
    name: ROOT / 'agents' / name / 'evaluator_transport.py'
    for name in ('agno', 'deepagents', 'langchain', 'livekit', 'pipecat', 'strands')
}
TRANSPORTS['crewai'] = ROOT / 'agents' / 'crewai' / 'transport.py'


def load(name, path):
    spec = importlib.util.spec_from_file_location(f'turn_deadline_{name}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HangingWorker:
    """A worker whose turn never answers, like a looping agent."""

    observes_replies = False

    def __init__(self):
        self.calls = 0
        self.cancelled = asyncio.Event()

    async def start(self):
        return ['Hi! How can I help you today?']

    async def turn(self, text):
        self.calls += 1
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()


class InFlightAgent:
    """A CrewAI agent whose SDK call is in flight until released, like a thread cancel cannot stop."""

    def __init__(self):
        self.release = asyncio.Event()
        self.finished = False

    async def kickoff_async(self, messages):
        await self.release.wait()
        self.finished = True
        return 'late reply'


class CrewAIDrainWorker:
    """Drive the real CrewAI kickoff from a turn, as CrewAIReference.turn does."""

    observes_replies = False

    def __init__(self, model):
        self.model = model
        self.agent = InFlightAgent()
        self.scope = model.Kickoff(threading.Event())
        self.draining = set()

    async def start(self):
        return ['Hi! How can I help you today?']

    async def turn(self, text):
        await self.model.kickoff(self.agent, [{'role': 'user', 'content': text}], self.scope,
                                 self.draining)
        return ['unreachable']


class TurnDeadlineTest(unittest.TestCase):
    def test_crewai_fails_at_the_deadline_while_its_call_in_flight_drains(self):
        model = load('crewai_model', ROOT / 'agents' / 'crewai' / 'model.py')
        transport = load('crewai_drain', TRANSPORTS['crewai'])

        async def run():
            worker = CrewAIDrainWorker(model)
            conversation = transport.Conversation(worker)
            conversation.turn_deadline_s = 0.2
            await conversation.turn('/session_start', 'rest')
            loop = asyncio.get_running_loop()
            began = loop.time()
            with self.assertRaises(transport.TurnDeadlineExceeded):
                await conversation.turn('Lock my card now!', 'rest')
            self.assertLess(loop.time() - began, 1.5)
            # The call in flight still runs, but no longer holds the conversation.
            self.assertTrue(worker.scope.stopped.is_set())
            self.assertEqual(len(worker.draining), 1)
            self.assertFalse(conversation.lock.locked())
            began = loop.time()
            with self.assertRaisesRegex(ValueError, 'failed on an earlier turn'):
                await conversation.turn('Lock my card now!', 'rest')
            self.assertLess(loop.time() - began, 0.1)
            self.assertFalse(worker.agent.finished)
            # Shutdown waits for the drain before the model client closes.
            closing = asyncio.create_task(model.drain(worker.draining))
            await asyncio.sleep(0.05)
            self.assertFalse(closing.done())
            worker.agent.release.set()
            await asyncio.wait_for(closing, 1)
            self.assertTrue(worker.agent.finished)
            self.assertEqual(worker.draining, set())

        asyncio.run(run())

    def test_crewai_reports_a_late_sdk_failure_in_the_worker_log(self):
        model = load('crewai_late_error', ROOT / 'agents' / 'crewai' / 'model.py')

        class FailingAgent(InFlightAgent):
            async def kickoff_async(self, messages):
                await self.release.wait()
                raise ValueError('reply rejected after cancellation')

        async def run():
            loop = asyncio.get_running_loop()
            unhandled = []
            loop.set_exception_handler(lambda _, context: unhandled.append(context))
            agent = FailingAgent()
            scope, draining = model.Kickoff(threading.Event()), set()
            turn = asyncio.create_task(model.kickoff(agent, [], scope, draining))
            await asyncio.sleep(0.05)
            turn.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await turn
            with self.assertLogs(model.__name__, 'WARNING') as logs:
                agent.release.set()
                await asyncio.sleep(0.05)
            self.assertEqual(draining, set())
            self.assertIn('failed (ValueError)', logs.output[0])
            await model.drain(draining)
            import gc
            gc.collect()
            await asyncio.sleep(0)
            self.assertEqual(unhandled, [])

        asyncio.run(run())

    def test_crewai_worker_drains_before_it_closes_the_policy(self):
        import sys
        sys.path.insert(0, str(ROOT))
        try:
            from agents.crewai import worker as crewai_worker
        finally:
            sys.path.remove(str(ROOT))
        order = []

        class Policy:
            async def aclose(self):
                order.append('policy closed')

        async def run():
            reference = crewai_worker.CrewAIReference(None, lambda *args: Policy(), 's', None)

            async def in_flight():
                await asyncio.sleep(0.05)
                order.append('drained')

            task = asyncio.create_task(in_flight())
            reference.draining.add(task)
            task.add_done_callback(reference.draining.discard)
            await reference.aclose()

        asyncio.run(run())
        self.assertEqual(order, ['drained', 'policy closed'])

    def test_every_transport_cancels_a_late_turn_and_fails_its_resend_at_once(self):
        for name, path in TRANSPORTS.items():
            with self.subTest(transport=name):
                module = load(name, path)
                self.assertTrue(0 < module.TURN_DEADLINE_S < 30)
                self.assertTrue(issubclass(module.TurnDeadlineExceeded, TimeoutError))

                async def run():
                    worker = HangingWorker()
                    args = (worker, 'sim-test') if name == 'livekit' else (worker,)
                    conversation = module.Conversation(*args)
                    conversation.turn_deadline_s = 0.2
                    self.assertEqual(await conversation.turn('/session_start', 'rest'),
                                     ['Hi! How can I help you today?'])
                    loop = asyncio.get_running_loop()
                    began = loop.time()
                    with self.assertRaisesRegex(module.TurnDeadlineExceeded, r'0\.2 s reply deadline'):
                        await conversation.turn('Lock my card now!', 'rest')
                    self.assertLess(loop.time() - began, 1.5)
                    self.assertTrue(worker.cancelled.is_set())
                    began = loop.time()
                    with self.assertRaisesRegex(ValueError, 'failed on an earlier turn'):
                        await conversation.turn('Lock my card now!', 'rest')
                    self.assertLess(loop.time() - began, 0.1)
                    self.assertEqual(worker.calls, 1)

                asyncio.run(run())

    def test_the_app_passes_its_deadline_to_each_conversation(self):
        for name, path in TRANSPORTS.items():
            with self.subTest(transport=name):
                source = path.read_text(encoding='utf-8')
                self.assertIn('turn_deadline_s=TURN_DEADLINE_S):', source)
                self.assertEqual(source.count('conversation.turn_deadline_s = turn_deadline_s'), 1)


if __name__ == '__main__':
    unittest.main()
