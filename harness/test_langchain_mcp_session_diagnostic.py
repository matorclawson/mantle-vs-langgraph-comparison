"""Failure classification controls; these do not establish MCP teardown."""
from contextlib import redirect_stdout
import io
import json
import logging
import unittest
from unittest.mock import AsyncMock, patch

from harness import langchain_mcp_session_diagnostic as diagnostic


class SessionClassificationTests(unittest.TestCase):
    def classify(self, result=None, error=None):
        out = io.StringIO()
        with patch.object(diagnostic, 'observe', AsyncMock(return_value=result, side_effect=error)), redirect_stdout(out):
            code = diagnostic.main()
        return code, json.loads(out.getvalue())

    def test_complete_observation_and_failures(self):
        complete = {'active': True, 'removed_while_running': True,
                    'server_task_stopped': True, 'server_error_count': 0}
        self.assertEqual(self.classify(complete.copy())[1]['outcome'], 'observed-close')
        for key, value in [('active', False), ('removed_while_running', False),
                           ('server_task_stopped', False), ('server_error_count', 1)]:
            with self.subTest(key=key):
                self.assertEqual(self.classify(dict(complete, **{key: value}))[0], 1)

    def test_invalid_observation_fails_closed(self):
        for row in (None, {}, {'active': True, 'removed_while_running': True,
                              'server_task_stopped': True, 'server_error_count': -1},
                    {'active': 1, 'removed_while_running': True,
                     'server_task_stopped': True, 'server_error_count': 0}):
            with self.subTest(row=row):
                self.assertEqual(self.classify(row), (1, {'outcome': 'unknown', 'error_type': 'InvalidObservation'}))

    def test_timeout_and_runtime_error_fail_closed(self):
        for error in (TimeoutError(), RuntimeError()):
            with self.subTest(error=error):
                self.assertEqual(self.classify(error=error),
                                 (1, {'outcome': 'unknown', 'error_type': type(error).__name__}))


class StartupFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_early_server_exit_closes_listener_and_removes_handler(self):
        logger = logging.getLogger('mcp.server.streamable_http')
        handlers_before = list(logger.handlers)

        class FailedServer:
            started = False
            should_exit = False
            listener = None

            async def serve(self, sockets):
                self.listener = sockets[0]

        server = FailedServer()
        with patch.object(diagnostic.uvicorn, 'Server', return_value=server):
            with self.assertRaisesRegex(RuntimeError, 'exited before readiness'):
                await diagnostic.observe()
        self.assertTrue(server.should_exit)
        self.assertIsNotNone(server.listener)
        self.assertEqual(server.listener.fileno(), -1)
        self.assertEqual(logger.handlers, handlers_before)
