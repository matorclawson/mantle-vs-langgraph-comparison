"""Offline controls for diagnostic classification, not MCP qualification."""
from contextlib import asynccontextmanager, redirect_stdout
import asyncio
import io
import json
import logging
import unittest
from unittest.mock import AsyncMock, patch

from harness import langchain_mcp_close_diagnostic as diagnostic


class ClassificationTests(unittest.TestCase):
    def run_main(self, observation=None, error=None):
        stream = io.StringIO()
        mock = AsyncMock(side_effect=error) if error else AsyncMock(return_value=observation)
        with patch.object(diagnostic, 'observe', mock), redirect_stdout(stream):
            code = diagnostic.main()
        return code, json.loads(stream.getvalue())

    def test_closed_context_without_logged_error_is_only_an_observation(self):
        code, row = self.run_main({'entered': True, 'exited': True, 'tool_count': 1,
                                   'server_error_count': 0})
        self.assertEqual((code, row['outcome']), (0, 'observed-close'))

    def test_logged_error_or_incomplete_context_is_unknown(self):
        for row in ({'entered': True, 'exited': True, 'tool_count': 1, 'server_error_count': 1},
                    {'entered': True, 'exited': False, 'tool_count': 1, 'server_error_count': 0},
                    {'entered': True, 'exited': True, 'tool_count': 0, 'server_error_count': 0}):
            with self.subTest(row=row):
                code, output = self.run_main(row)
                self.assertEqual((code, output['outcome']), (1, 'unknown'))

    def test_timeout_is_unknown(self):
        code, row = self.run_main(error=TimeoutError())
        self.assertEqual((code, row), (1, {'outcome': 'unknown', 'error_type': 'TimeoutError'}))


class ObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_blocked_close_is_cancelled_by_real_deadline(self):
        logger = logging.getLogger('mcp.server.streamable_http')
        handlers_before = list(logger.handlers)
        cleanup_started = asyncio.Event()
        cleanup_cancelled = asyncio.Event()

        @asynccontextmanager
        async def fixture():
            yield [object()]
            cleanup_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cleanup_cancelled.set()
                raise

        with patch.object(diagnostic, 'mock_mcp', fixture):
            with self.assertRaises(TimeoutError):
                await diagnostic.observe(timeout=0.05)
        self.assertTrue(cleanup_started.is_set())
        self.assertTrue(cleanup_cancelled.is_set())
        self.assertEqual(logger.handlers, handlers_before)

    async def test_error_log_is_counted_and_handler_is_removed(self):
        logger = logging.getLogger('mcp.server.streamable_http')
        handlers_before = list(logger.handlers)

        @asynccontextmanager
        async def fixture():
            yield [object()]
            logger.error('controlled diagnostic error')

        with patch.object(diagnostic, 'mock_mcp', fixture), self.assertLogs(logger, level='ERROR'):
            row = await diagnostic.observe()
        self.assertEqual(row, {'entered': True, 'exited': True, 'tool_count': 1,
                               'server_error_count': 1})
        self.assertEqual(logger.handlers, handlers_before)
