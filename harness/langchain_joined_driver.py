"""Compose the native LangChain worker with the stock scripted scorer.

Call only inside a process-wide outbound-denying sandbox inherited by children.
This module does not launch itself or establish that sandbox.
"""
import asyncio
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from adapter_live import execute, seed_tokenizer
from fixture_gateway import fixture_gateway
from langchain_joined_fixture import scripted_scorer_routes
from langchain_scorer_gateway import scorer_gateways
from run import stage

SCENARIO = 'bill_inquiry_happy_path'
CONSTRUCTION_KEY = 'synthetic-unused-construction-key'


def agent_gateway(steps, requests, listeners=None):
    @contextmanager
    def gateway(capability, _key, *, role, admit):
        def respond(path, body):
            requests.append((role, path))
            if role == 'retrieval' and path == '/v1/embeddings':
                return {'object': 'list', 'model': body['model'],
                        'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                                 for i, _ in enumerate(body['input'])],
                        'usage': {'prompt_tokens': 0, 'total_tokens': 0}}
            if role != 'agent' or path != '/v1/chat/completions' or not steps:
                raise ValueError('Unexpected scripted worker request')
            name, arguments, spoken = steps.pop(0)
            message = {'role': 'assistant', 'content': spoken}
            if name:
                if name not in {item['function']['name'] for item in body['tools']}:
                    raise ValueError('Expected tool was not offered')
                message['tool_calls'] = [{'id': 'fixture-' + str(len(steps)), 'type': 'function',
                                          'function': {'name': name, 'arguments': json.dumps(arguments)}}]
            return {'id': 'fixture', 'object': 'chat.completion', 'created': 0, 'model': 'gpt-5.2',
                    'usage': {'prompt_tokens': 20, 'completion_tokens': 8, 'total_tokens': 28},
                    'choices': [{'index': 0, 'message': message,
                                 'finish_reason': 'tool_calls' if name else 'stop'}]}
        with fixture_gateway(capability, respond,
                             listener=None if listeners is None else listeners[role]) as port:
            yield port
    return gateway


async def run(root, worker_python, *, listeners=None):
    """Run a single staged sample; caller owns sandbox and an empty root."""
    if listeners is not None and set(listeners) != {'simulator', 'judge', 'agent', 'retrieval', 'mcp', 'worker'}:
        raise ValueError('Expected all six fixture and service listeners')
    if listeners is not None and len({sock.getsockname() for sock in listeners.values()}) != 6:
        raise ValueError('Fixture listener addresses must be distinct')
    from rasa.builder.copilot.mcp_server.tools import evaluate_agent
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir() or any(root.iterdir()):
        raise ValueError('Expected an empty unredirected absolute owned directory')
    project, scratch, tokenizer, logs = [root / name for name in ('project', 'scratch', 'tokenizer', 'logs')]
    for path in (project, scratch, tokenizer, logs):
        path.mkdir(mode=0o700)
    if os.environ.get('OPENAI_API_KEY') or os.environ.get('RASA_LICENSE'):
        raise ValueError('Inherited credentials are not admitted to this fixture')
    os.environ.update(OPENAI_API_KEY=CONSTRUCTION_KEY, RASA_LICENSE='synthetic-unused-license',
                      RASA_COLLECT_ENGINE_TOKEN_USAGE='1', SANIC_WORKERS='1',
                      RASA_FEATURE_FLAG_SIM_EVAL_EXTENDED='true', LITELLM_LOCAL_MODEL_COST_MAP='True')
    stage(project, [SCENARIO])
    seed_tokenizer(tokenizer, [Path(worker_python), Path(sys.executable)])
    steps = [('transfer_to_bill_inquiry', {}, ''), ('get_current_bill', {}, ''),
             (None, {}, 'Your June mobile bill is $142.50, due July 15, 2026.'),
             ('finish_task', {}, ''), (None, {}, 'Goodbye.')]
    requests = []
    with scorer_gateways(CONSTRUCTION_KEY, listeners=None if listeners is None else
                         {role: listeners[role] for role in ('simulator', 'judge')}) as (scorer, binding):
        with scripted_scorer_routes(evaluate_agent, binding) as calls:
            records = await execute('langchain', project=project, scratch=scratch, tokenizer=tokenizer,
                                    log_dir=logs, timestamp='joined-fixture', runs=1,
                                    max_conversations=1, api_key=CONSTRUCTION_KEY,
                                    gateway=agent_gateway(steps, requests, listeners), worker_python=worker_python,
                                    mcp_listener=None if listeners is None else listeners['mcp'],
                                    worker_listener=None if listeners is None else listeners['worker'])
        scorer.verify()
    if len(calls) != 1 or steps or records != [{'state': 'stopped', 'conversations': 1, 'shutdown': True}]:
        raise ValueError('Joined worker or evaluator lifecycle incomplete')
    if not any(role == 'agent' for role, _ in requests) or not any(role == 'retrieval' for role, _ in requests):
        raise ValueError('Worker fixture requests incomplete')
    artifact = project / 'eval' / 'results' / 'joined-fixture' / SCENARIO / 'run_1.json'
    if artifact.resolve() != artifact or not artifact.is_file():
        raise ValueError('Missing or redirected score artifact')
    raw = artifact.read_bytes()
    score = json.loads(raw)
    if (score.get('scenario_slug'), score.get('run_index')) != (SCENARIO, 1):
        raise ValueError('Unexpected score identity')
    return {'scenario': SCENARIO, 'artifact': str(artifact.relative_to(root)),
            'artifact_sha256': sha256(raw).hexdigest(), 'worker_shutdown': records,
            'scorer_calls': scorer.calls, 'worker_requests': requests}
