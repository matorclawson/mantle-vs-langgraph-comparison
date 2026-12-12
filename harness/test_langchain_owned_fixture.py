import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from contextlib import ExitStack

from langchain_owned_fixture import ROOT, run_fixture_services


class OwnedFixtureTests(unittest.TestCase):
    def test_real_entrypoint_and_binding_are_passed_to_owner(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT)))
            sockets = [stack.enter_context(socket.socket()) for _ in range(4)]
            for listener in sockets:
                listener.bind(('127.0.0.1', 0))
            mcp, worker, agent, retrieval = sockets
            capability = 'm' * 32
            def owner(supervisor, commands, **kwargs):
                self.assertEqual(supervisor, ['fixture-supervisor'])
                self.assertEqual(commands[0][2], str(ROOT / 'harness' / 'adapter_mcp_child.py'))
                self.assertEqual(commands[1][2:4], ['-m', 'agents.langchain.worker'])
                self.assertEqual(kwargs['service_protocols'], ('mcp-http', 'worker-json'))
                self.assertEqual(kwargs['mcp_readiness'], (mcp.getsockname()[1], capability))
                binding = json.loads(kwargs['service_inputs'][1])
                self.assertEqual(binding['mcp_port'], mcp.getsockname()[1])
                self.assertEqual(binding['gateway_port'], agent.getsockname()[1])
                self.assertEqual(binding['retrieval_port'], retrieval.getsockname()[1])
                self.assertEqual(binding['mcp_token'], capability)
                for descriptors, original in zip(kwargs['service_pass_fds'], (mcp, worker)):
                    self.assertGreaterEqual(descriptors[0], 3)
                    with socket.fromfd(descriptors[0], socket.AF_INET, socket.SOCK_STREAM) as duplicate:
                        self.assertEqual(duplicate.getsockname(), original.getsockname())
                self.assertNotIn('OPENAI_API_KEY', kwargs['service_envs'][1])
                return 'owned'
            result = run_fixture_services(['fixture-supervisor'], mcp_python=sys.executable,
                worker_python=sys.executable, mcp_listener=mcp, worker_listener=worker,
                agent=(agent.getsockname()[1], 'a' * 32), retrieval=(retrieval.getsockname()[1], 'r' * 32),
                mcp_capability=capability, scratch=root, tokenizer_cache=root, base_env={},
                timeout=5, receipt_path=root / 'receipt.json', owner=owner)
            self.assertEqual(result, 'owned')
            self.assertGreaterEqual(mcp.fileno(), 0)
            self.assertGreaterEqual(worker.fileno(), 0)

    def test_credential_environment_is_refused_before_launch(self):
        with self.assertRaises(ValueError):
            run_fixture_services([], mcp_python=sys.executable, worker_python=sys.executable,
                mcp_listener=None, worker_listener=None, agent=None, retrieval=None,
                mcp_capability='m' * 32, scratch=ROOT, tokenizer_cache=ROOT,
                base_env={'OPENAI_API_KEY': 'never-read'}, timeout=5, receipt_path=ROOT / 'unused')
