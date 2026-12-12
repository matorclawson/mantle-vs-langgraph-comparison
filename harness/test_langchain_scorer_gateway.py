"""Exercise distinct authenticated loopback scorer routes and teardown."""
import http.client
import json
import unittest
from langchain_scorer_gateway import scorer_gateways


def request(port, key, body):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        conn.request('POST', '/v1/chat/completions', json.dumps(body),
                     {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


class GatewayTest(unittest.TestCase):
    def test_distinct_capabilities_and_listener_shutdown(self):
        body = {'model': 'gpt-5.1', 'reasoning_effort': 'none'}
        with scorer_gateways('synthetic-only') as (fixture, binding):
            simulator, judge = binding['simulator'], binding['judge']
            sim_port, judge_port = [int(item[0].rsplit(':', 1)[1].split('/')[0]) for item in (simulator, judge)]
            self.assertNotEqual(simulator[1], judge[1])
            self.assertEqual(request(sim_port, judge[1], body)[0], 401)
            self.assertEqual(request(judge_port, simulator[1], body)[0], 401)
            for _ in range(2):
                self.assertEqual(request(sim_port, simulator[1], body)[0], 200)
            for prompt in ('You are an expert evaluator', 'You are evaluating whether'):
                self.assertEqual(request(judge_port, judge[1], {**body, 'messages': [{'content': prompt}]})[0], 200)
            fixture.verify()
        for port in (sim_port, judge_port):
            with self.assertRaises(OSError):
                request(port, 'invalid', body)
