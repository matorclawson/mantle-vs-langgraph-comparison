import asyncio
from contextlib import contextmanager
from pathlib import Path
import sys
import subprocess
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from hashlib import sha256

from adapter_live import cohort_size, execute, seed_tokenizer, TOKENIZER_NAME
from run import stage

ROOT = Path(__file__).resolve().parents[1]

class LiveWiringTests(unittest.TestCase):
    def test_reserved_supervisor_listeners_are_forwarded(self):
        mcp_listener, worker_listener = object(), object()
        @contextmanager
        def gateway(_capability, _key, *, role, admit):
            yield {'agent': 21001, 'retrieval': 21002}[role]
        @contextmanager
        def mcp(_python, _capability, *, log_path, listener):
            self.assertIs(listener, mcp_listener)
            yield 21003
        async def runner(_framework, **kwargs):
            self.assertIs(kwargs['worker_listener'], worker_listener)
            kwargs['record_shutdown']({'state': 'stopped'})
        with TemporaryDirectory(dir=ROOT) as tmp:
            result = asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1,
                api_key='synthetic', gateway=gateway, mcp=mcp, runner=runner,
                worker_python=sys.executable, mcp_listener=mcp_listener,
                worker_listener=worker_listener))
        self.assertEqual(result, [{'state': 'stopped'}])

    def test_staged_cohort_fits_worker_sender_limit(self):
        with TemporaryDirectory(dir=ROOT) as tmp:
            project = Path(tmp)
            stage(project, None)
            self.assertEqual(cohort_size(project, 3), 93)
            (project / 'eval' / 'scenarios' / 'extra.yml').write_text('fixture')
            with self.assertRaisesRegex(ValueError, '96'):
                cohort_size(project, 3)
            stage(project, ['order_status_happy_path'])
            self.assertEqual(cohort_size(project, 1), 1)

    def test_tokenizer_preflight_verifies_installed_bytes(self):
        with TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            python = root / 'bin' / 'python'
            python.parent.mkdir()
            python.touch()
            source = root / 'site' / TOKENIZER_NAME
            source.parent.mkdir()
            source.write_bytes(b'fixture-tokenizer')
            cache = root / 'cache'
            cache.mkdir()
            class Result:
                returncode = 0
                stdout = str(source)
            with patch('adapter_live.subprocess.run', return_value=Result()), \
                 patch('adapter_live.TOKENIZER_SHA256', sha256(b'fixture-tokenizer').hexdigest()):
                seed_tokenizer(cache, [python])
                self.assertEqual((cache / TOKENIZER_NAME).read_bytes(), b'fixture-tokenizer')
                source.write_bytes(b'altered')
                with self.assertRaisesRegex(RuntimeError, 'Verified cl100k tokenizer'):
                    seed_tokenizer(cache, [python])

    def test_adapter_command_refuses_no_key_without_writing(self):
        env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'}
        with TemporaryDirectory(dir=ROOT) as tmp:
            clone = Path(tmp)
            shutil.copy2(ROOT / 'run.sh', clone / 'run.sh')
            shutil.copytree(ROOT / 'harness', clone / 'harness',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            before = {p.relative_to(clone) for p in clone.rglob('*')}
            for framework in ('agno', 'crewai', 'deepagents', 'langchain', 'livekit', 'pipecat', 'strands'):
                for arguments in ([framework], [framework, '--smoke'], ['--smoke', framework]):
                    with self.subTest(arguments=arguments):
                        result = subprocess.run([str(clone / 'run.sh'), *arguments], cwd=clone,
                                                env=env, capture_output=True, text=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('Missing OPENAI_API_KEY, RASA_LICENSE', result.stderr)
            self.assertEqual(before, {p.relative_to(clone) for p in clone.rglob('*')})

    def test_execute_rejects_invalid_callback(self):
        with self.assertRaisesRegex(ValueError, 'callback'):
            asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=ROOT, timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                worker_python=sys.executable, admit_request=False))

    def test_services_route_worker_and_shutdown_without_keys(self):
        events = []
        @contextmanager
        def gateway(capability, api_key, *, role, admit):
            self.assertEqual(api_key, 'synthetic')
            self.assertTrue(admit(role, '/fixture', {}))
            events.append(('start', role))
            try: yield {'agent': 21001, 'retrieval': 21002}[role]
            finally: events.append(('stop', role))
        @contextmanager
        def mcp(_python, _capability, *, log_path):
            events.append(('start', 'mcp'))
            try: yield 21003
            finally: events.append(('stop', 'mcp'))
        async def runner(framework, **kwargs):
            self.assertEqual(framework, 'langchain')
            self.assertNotIn('OPENAI_API_KEY', kwargs['worker_env'])
            self.assertEqual(kwargs['worker_env']['MCP_BANKING_TOKEN'], kwargs['routes']['mcp'][1])
            self.assertEqual({k: v[0] for k, v in kwargs['routes'].items()},
                             {'agent': 21001, 'retrieval': 21002, 'mcp': 21003})
            events.append('evaluate')
            kwargs['record_shutdown']({'state': 'stopped'})
        with TemporaryDirectory(dir=ROOT) as tmp:
            result = asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                gateway=gateway, mcp=mcp, runner=runner, worker_python=sys.executable,
                admit_request=lambda *_: True))
            self.assertIn('stopped', (Path(tmp) / 'worker-shutdown.json').read_text())
        self.assertEqual(result, [{'state': 'stopped'}])
        self.assertEqual(events, [('start', 'agent'), ('start', 'retrieval'), ('start', 'mcp'),
                                  'evaluate', ('stop', 'mcp'), ('stop', 'retrieval'), ('stop', 'agent')])

    def test_crewai_selects_supervised_server_entry(self):
        @contextmanager
        def gateway(_capability, _key, *, role, admit):
            yield {'agent': 21001, 'retrieval': 21002}[role]
        @contextmanager
        def mcp(_python, _capability, *, log_path):
            yield 21003
        async def runner(framework, **kwargs):
            self.assertEqual(framework, 'crewai')
            self.assertEqual(kwargs['worker_argv'][-2:], ['-m', 'harness.crewai_server'])
            kwargs['record_shutdown']({'state': 'stopped'})
        with TemporaryDirectory(dir=ROOT) as tmp:
            asyncio.run(execute('crewai', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1,
                api_key='synthetic', gateway=gateway, mcp=mcp, runner=runner,
                worker_python=sys.executable))

    def test_strands_starts_with_stock_suite_binding(self):
        @contextmanager
        def gateway(_capability, _key, *, role, admit):
            yield {'agent': 21001, 'retrieval': 21002}[role]
        @contextmanager
        def mcp(_python, _capability, *, log_path):
            yield 21003
        async def runner(framework, **kwargs):
            self.assertEqual(framework, 'strands')
            # The shared binding always carries mcp_port and mcp_token, which
            # the Strands worker accepts only in its stock-suite mode.
            self.assertEqual(kwargs['worker_argv'][-3:], ['-m', 'agents.strands.worker', '--stock-suite'])
            kwargs['record_shutdown']({'state': 'stopped'})
        with TemporaryDirectory(dir=ROOT) as tmp:
            asyncio.run(execute('strands', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1,
                api_key='synthetic', gateway=gateway, mcp=mcp, runner=runner,
                worker_python=sys.executable))

    def test_real_worker_socket_gateway_and_shutdown_with_scripted_responses(self):
        import socket
        from adapter_lifecycle import run_worker_evaluation
        from fixture_gateway import fixture_gateway
        program = r'''
import http.client,json,socket,sys
listener=socket.socket(fileno=int(sys.argv[-1])); binding=json.loads(sys.stdin.readline())
conn=http.client.HTTPConnection('127.0.0.1',binding['gateway_port'],timeout=3)
conn.request('POST','/v1/chat/completions','{}',{'Authorization':'Bearer '+binding['capability']})
assert conn.getresponse().status == 200
conn.close(); print(json.dumps({'state':'ready'}),flush=True)
client,_=listener.accept(); client.sendall(b'fixture'); client.close()
sys.stdin.read(); listener.close(); print(json.dumps({'state':'stopped','conversations':1}),flush=True)
'''
        @contextmanager
        def gateway(capability, _key, *, role, admit):
            with fixture_gateway(capability, lambda path, body: {'fixture': role}) as port:
                yield port
        @contextmanager
        def mcp(_python, _cap, *, log_path):
            # This test exercises the controller/worker path; MCP is tested separately.
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0)); sock.listen()
                yield sock.getsockname()[1]
        async def evaluator(_framework, _project, url, _timestamp, _runs):
            port = int(url.rsplit(':', 1)[1])
            with socket.create_connection(('127.0.0.1', port), timeout=3) as client:
                self.assertEqual(client.recv(20), b'fixture')
        async def runner(framework, **kwargs):
            kwargs['worker_argv'] = [sys.executable, '-c', program]
            await run_worker_evaluation(framework, **kwargs)
        with TemporaryDirectory(dir=ROOT) as tmp:
            result = asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                evaluate=evaluator, gateway=gateway, mcp=mcp, runner=runner, worker_python=sys.executable,
                admit_request=lambda *_: True))
            self.assertEqual(result, [{'state': 'stopped', 'conversations': 1}])
