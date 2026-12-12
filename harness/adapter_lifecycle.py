"""Run a registered evaluator against a supervised inherited-listener worker.

The caller owns admission, the three loopback services, project staging, and
result retention. This function never loads credentials or creates services.
"""
import asyncio
from pathlib import Path

from adapter_bindings import build_binding
from adapter_evaluator import evaluate_native
from adapter_process import worker_process


async def run_worker_evaluation(framework, *, worker_argv, worker_env, root,
                                project, timestamp, runs, routes, scratch,
                                tokenizer_cache, max_conversations,
                                record_shutdown, evaluate=evaluate_native,
                                worker=worker_process, worker_listener=None):
    """Evaluate one previously admitted cohort and retain its shutdown record.

    The caller must reserve every unit before entering this function; neither a
    successful worker startup nor this helper constitutes admission.
    """
    if not callable(record_shutdown):
        raise ValueError('A durable shutdown record callback is required')
    if set(routes) != {'agent', 'retrieval', 'mcp'}:
        raise ValueError('Expected agent, retrieval and mcp routes')
    if any(name in worker_env for name in ('OPENAI_API_KEY', 'RASA_LICENSE')):
        raise ValueError('Provider credentials must not be passed to the worker')
    binding = build_binding(framework, agent=routes['agent'],
                            retrieval=routes['retrieval'], mcp=routes['mcp'],
                            scratch=scratch, tokenizer_cache=tokenizer_cache,
                            max_conversations=max_conversations)
    worker_options = {'listener': worker_listener} if worker_listener is not None else {}
    with worker(worker_argv, binding, cwd=Path(root), env=worker_env,
                timeout=180, on_stopped=record_shutdown, **worker_options) as (port, _ready):
        await evaluate(framework, Path(project), f'http://127.0.0.1:{port}',
                       timestamp, runs)
