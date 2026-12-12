"""Local failure controls for the experimental ordered-close probe."""
import asyncio
import logging
import unittest
from unittest.mock import patch

import httpx
from harness import langchain_mcp_ordered_close_probe as probe


class DeleteControls(unittest.IsolatedAsyncioTestCase):
    async def check_responses(self, responses, expected_requests, error=None):
        requests = []
        def handler(request):
            requests.append(request)
            return responses[len(requests) - 1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            if error:
                with self.assertRaisesRegex(RuntimeError, error):
                    await probe.delete_session(client, 'http://127.0.0.1:8000/mcp/', 'session')
            else:
                await probe.delete_session(client, 'http://127.0.0.1:8000/mcp/', 'session')
        self.assertEqual(len(requests), expected_requests)
        for request in requests:
            self.assertEqual(request.method, 'DELETE')
            self.assertEqual(request.headers['mcp-session-id'], 'session')

    async def test_same_origin_redirect_and_success(self):
        await self.check_responses([httpx.Response(307, headers={'location': '/mcp'}),
                                    httpx.Response(204)], 2)

    async def test_cross_origin_and_missing_redirect_are_refused(self):
        await self.check_responses([httpx.Response(307, headers={'location': 'http://example.invalid/mcp'})],
                                   1, 'Cross-origin')
        await self.check_responses([httpx.Response(307)], 1, 'without location')

    async def test_second_redirect_and_error_are_refused(self):
        await self.check_responses([httpx.Response(307, headers={'location': '/mcp'}),
                                    httpx.Response(307, headers={'location': '/again'})], 2, 'returned 307')
        await self.check_responses([httpx.Response(500)], 1, 'returned 500')


class TimeoutControl(unittest.IsolatedAsyncioTestCase):
    async def test_cooperative_startup_timeout_closes_listener_and_handler(self):
        logger = logging.getLogger('mcp.server.streamable_http')
        before = list(logger.handlers)

        class SlowServer:
            started = False
            should_exit = False
            listener = None
            async def serve(self, sockets):
                self.listener = sockets[0]
                while not self.should_exit:
                    await asyncio.sleep(0.001)

        server = SlowServer()
        with patch.object(probe.uvicorn, 'Server', return_value=server):
            with self.assertRaises(TimeoutError):
                await probe.observe(timeout=0.05)
        self.assertTrue(server.should_exit)
        self.assertEqual(server.listener.fileno(), -1)
        self.assertEqual(logger.handlers, before)
