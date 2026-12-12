"""Bounded in-process MCP close diagnostic; not a process-containment proof.

Run only under an independently managed deadline and offline network policy.
An error log, timeout or incomplete close makes the outcome unknown.
"""
import asyncio
import json
import logging
import os
import sys

if os.environ.get('LITELLM_LOCAL_MODEL_COST_MAP') != 'True':
    raise SystemExit('Set LITELLM_LOCAL_MODEL_COST_MAP=True before starting')

from agents.langchain.test_lane import mock_mcp


class ErrorCounter(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.count = 0

    def emit(self, record):
        self.count += 1


async def observe(timeout=15):
    handler = ErrorCounter()
    logger = logging.getLogger('mcp.server.streamable_http')
    logger.addHandler(handler)
    entered = False
    exited = False
    tools_count = 0
    try:
        async with asyncio.timeout(timeout):
            async with mock_mcp() as tools:
                entered = True
                tools_count = len(tools)
            exited = True
    finally:
        logger.removeHandler(handler)
    return {'entered': entered, 'exited': exited, 'tool_count': tools_count,
            'server_error_count': handler.count}


def main():
    try:
        result = asyncio.run(observe())
    except Exception as error:
        print(json.dumps({'outcome': 'unknown', 'error_type': type(error).__name__}))
        return 1
    result['outcome'] = ('observed-close' if result['entered'] and result['exited']
                         and result['tool_count'] > 0 and not result['server_error_count']
                         else 'unknown')
    print(json.dumps(result, sort_keys=True))
    return 0 if result['outcome'] == 'observed-close' else 1


if __name__ == '__main__':
    sys.exit(main())
