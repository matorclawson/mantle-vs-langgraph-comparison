"""Experimental close ordering; requires external deadline and offline policy.

Private SDK registries are observations, not independent teardown evidence.
"""
import asyncio
import json
import logging
import os
import secrets
import socket

if os.environ.get('LITELLM_LOCAL_MODEL_COST_MAP') != 'True':
    raise SystemExit('Set LITELLM_LOCAL_MODEL_COST_MAP=True before starting')

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.streamable_http import GET_STREAM_KEY
from shared_mcp_server.server import app, authenticated_http_app
from shared_mock_data import data as mock_data
from harness.langchain_mcp_close_diagnostic import ErrorCounter


async def delete_session(client, url, session_id):
    headers = {'Mcp-Session-Id': session_id, 'Mcp-Protocol-Version': '2025-11-25'}
    response = await client.delete(url, headers=headers)
    if response.status_code in (307, 308):
        location = response.headers.get('location')
        if not location:
            raise RuntimeError('Redirect without location')
        target = response.url.join(location)
        if (target.scheme, target.host, target.port) != (response.url.scheme,
                                                        response.url.host,
                                                        response.url.port):
            raise RuntimeError('Cross-origin redirect refused')
        response = await client.delete(target, headers=headers)
    if response.status_code not in (200, 204):
        raise RuntimeError(f'DELETE returned {response.status_code}')


async def observe(timeout=15):
    handler = ErrorCounter()
    logger = logging.getLogger('mcp.server.streamable_http')
    logger.addHandler(handler)
    arrived = set()
    both_arrived = asyncio.Event()

    async def ordered_close_barrier_control(number: int) -> dict:
        arrived.add(number)
        if arrived == {1, 2}:
            both_arrived.set()
        await both_arrived.wait()
        return {'number': number}

    app.add_tool(ordered_close_barrier_control)
    try:
        async with asyncio.timeout(timeout):
            token = secrets.token_hex(24)
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen()
                url = f'http://127.0.0.1:{listener.getsockname()[1]}/mcp/'
                server = uvicorn.Server(uvicorn.Config(authenticated_http_app(app, token),
                                                       lifespan='on', access_log=False, log_level='warning'))
                task = asyncio.create_task(server.serve(sockets=[listener]))
                try:
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError('Server exited before readiness')
                        await asyncio.sleep(0.01)
                    manager = app.session_manager
                    async with httpx.AsyncClient(headers={'Authorization': f'Bearer {token}'},
                                                 trust_env=False, timeout=5) as client:
                        async with streamable_http_client(url, http_client=client, terminate_on_close=False) as streams:
                            async with ClientSession(*streams[:2]) as session:
                                await session.initialize()
                                session_id = streams[2]()
                                if not session_id or session_id not in manager._server_instances:
                                    raise RuntimeError('Missing active session')
                                transport = manager._server_instances[session_id]
                                while GET_STREAM_KEY not in transport._request_streams:
                                    await asyncio.sleep(0.01)
                                result = await session.call_tool('get_accounts', {'customer_id': 'CUST_001'})
                                content = result.structuredContent
                                if content is None and len(result.content) == 1 and result.content[0].type == 'text':
                                    content = json.loads(result.content[0].text)
                                if result.isError or content != {'accounts': mock_data.ACCOUNTS}:
                                    raise RuntimeError('Mock tool response mismatch')
                                results = await asyncio.gather(*(
                                    session.call_tool('ordered_close_barrier_control', {'number': number})
                                    for number in (1, 2)))
                                for number, result in zip((1, 2), results):
                                    content = result.structuredContent
                                    if content is None and len(result.content) == 1 and result.content[0].type == 'text':
                                        content = json.loads(result.content[0].text)
                                    if result.isError or content != {'number': number}:
                                        raise RuntimeError('Concurrent tool response mismatch')
                                if not both_arrived.is_set():
                                    raise RuntimeError('Concurrent barrier not reached')
                        while GET_STREAM_KEY in transport._request_streams:
                            await asyncio.sleep(0.01)
                        if task.done() or session_id not in manager._server_instances:
                            raise RuntimeError('Session ended before DELETE')
                        await delete_session(client, url, session_id)
                        while session_id in manager._server_instances:
                            await asyncio.sleep(0.01)
                finally:
                    server.should_exit = True
                    await task
    finally:
        app.remove_tool('ordered_close_barrier_control')
        logger.removeHandler(handler)
    return {'mock_tool_response_matched': True, 'concurrent_barrier_responses_matched': True,
            'get_observed_then_removed': True, 'session_removed': True,
            'server_task_returned': True, 'server_error_count': handler.count}


def main():
    try:
        result = asyncio.run(observe())
    except Exception as error:
        result = {'outcome': 'unknown', 'error_type': type(error).__name__}
        if type(error) is RuntimeError:
            result['reason'] = str(error)
        if isinstance(error, BaseExceptionGroup):
            pending = [error]
            types = []
            while pending:
                current = pending.pop()
                if isinstance(current, BaseExceptionGroup):
                    pending.extend(current.exceptions)
                else:
                    types.append(type(current).__name__)
                    if type(current) is RuntimeError and str(current) == 'Mock tool response mismatch':
                        result['reason'] = 'Mock tool response mismatch'
            result['leaf_error_types'] = sorted(types)
        print(json.dumps(result))
        return 1
    result['outcome'] = 'observed' if result['server_error_count'] == 0 else 'unknown'
    print(json.dumps(result, sort_keys=True))
    return 0 if result['outcome'] == 'observed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
