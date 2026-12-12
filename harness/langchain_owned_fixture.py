"""Experimental wiring of real fixture services to the direct owner.

This is not an evaluator entry point or a containment qualification.
"""
from contextlib import ExitStack
import json
from pathlib import Path

from adapter_bindings import build_binding
from langchain_service_owner import run_owned_services
from reserved_listener import service_listener

ROOT = Path(__file__).resolve().parents[1]


def run_fixture_services(supervisor_argv, *, mcp_python, worker_python, mcp_listener,
                         worker_listener, agent, retrieval, mcp_capability,
                         scratch, tokenizer_cache, base_env, timeout, receipt_path,
                         owner=run_owned_services):
    """Launch the actual MCP and LangChain worker under the experimental owner."""
    if (not isinstance(base_env, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                              for k, v in base_env.items())
            or set(base_env) - {'PATH', 'HOME', 'TMPDIR', 'LANG'}):
        raise ValueError('Expected only scoped process environment settings')
    interpreters = [Path(mcp_python), Path(worker_python)]
    if any(not p.is_absolute() or not p.is_file() for p in interpreters):
        raise ValueError('Expected absolute existing interpreters')
    if mcp_listener is None or worker_listener is None:
        raise ValueError('Expected reserved service listeners')
    with ExitStack() as stack:
        mcp = stack.enter_context(service_listener(mcp_listener))
        worker = stack.enter_context(service_listener(worker_listener))
        mcp_port = mcp.getsockname()[1]
        if mcp_port == worker.getsockname()[1]:
            raise ValueError('Service listeners must be distinct')
        binding = build_binding('langchain', agent=agent, retrieval=retrieval,
                                mcp=(mcp_port, mcp_capability), scratch=scratch,
                                tokenizer_cache=tokenizer_cache, max_conversations=1)
        mcp_env = dict(base_env, MCP_BANKING_TOKEN=mcp_capability, MCP_BIND_HOST='127.0.0.1',
                       AUTH_ENABLED='true', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(ROOT))
        worker_env = dict(base_env, MCP_BANKING_TOKEN=mcp_capability, PYTHONDONTWRITEBYTECODE='1',
                          LITELLM_LOCAL_MODEL_COST_MAP='True',
                          PYTHONPATH=f'{ROOT}:{ROOT / "agents" / "langgraph_native"}')
        commands = ([str(interpreters[0]), '-B', str(ROOT / 'harness' / 'adapter_mcp_child.py'), str(mcp.fileno())],
                    [str(interpreters[1]), '-B', '-m', 'agents.langchain.worker', '--listener-fd', str(worker.fileno())])
        return owner(supervisor_argv, commands, env=base_env, timeout=timeout,
                     service_envs=(mcp_env, worker_env), service_cwds=(ROOT, ROOT),
                     service_pass_fds=((mcp.fileno(),), (worker.fileno(),)),
                     service_inputs=(None, (json.dumps(binding) + '\n').encode()),
                     service_protocols=('mcp-http', 'worker-json'),
                     mcp_readiness=(mcp_port, mcp_capability), receipt_path=receipt_path)
