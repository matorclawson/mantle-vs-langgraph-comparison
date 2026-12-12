"""Observe one owned MCP session; not an independent process-lifetime proof.

Requires an external deadline and offline network policy. SDK-private registry
observations are point-in-time and coupled to the pinned implementation.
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
from shared_mcp_server.server import app, authenticated_http_app

from harness.langchain_mcp_close_diagnostic import ErrorCounter


async def observe():
    handler = ErrorCounter()
    logger = logging.getLogger('mcp.server.streamable_http')
    logger.addHandler(handler)
    active = removed = stopped = False
    try:
        async with asyncio.timeout(15):
            token = secrets.token_hex(24)
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen()
                url = f'http://127.0.0.1:{listener.getsockname()[1]}/mcp/'
                server = uvicorn.Server(uvicorn.Config(
                    authenticated_http_app(app, token), lifespan='on', access_log=False, log_level='warning'))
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
                        async with streamable_http_client(url, http_client=client) as streams:
                            async with ClientSession(*streams[:2]) as session:
                                await session.initialize()
                                session_id = streams[2]()
                                if not session_id:
                                    raise RuntimeError('Missing session identity')
                                active = session_id in manager._server_instances
                        # Observe removal before stopping the server manager.
                        while session_id in manager._server_instances:
                            await asyncio.sleep(0.01)
                        removed = not task.done() and server.started
                finally:
                    server.should_exit = True
                    await task
                    stopped = task.done() and not task.cancelled() and task.exception() is None
    finally:
        logger.removeHandler(handler)
    return {'active': active, 'removed_while_running': removed, 'server_task_stopped': stopped,
            'server_error_count': handler.count}


def main():
    try:
        result = asyncio.run(observe())
    except Exception as error:
        print(json.dumps({'outcome': 'unknown', 'error_type': type(error).__name__}))
        return 1
    valid = (isinstance(result, dict)
             and all(type(result.get(key)) is bool for key in
                     ('active', 'removed_while_running', 'server_task_stopped'))
             and type(result.get('server_error_count')) is int
             and result['server_error_count'] >= 0)
    if not valid:
        print(json.dumps({'outcome': 'unknown', 'error_type': 'InvalidObservation'}))
        return 1
    result['outcome'] = ('observed-close' if result['active'] and result['removed_while_running']
                         and result['server_task_stopped'] and result['server_error_count'] == 0 else 'unknown')
    print(json.dumps(result, sort_keys=True))
    return 0 if result['outcome'] == 'observed-close' else 1


if __name__ == '__main__':
    raise SystemExit(main())
