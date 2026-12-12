import json
import unittest
from langchain_scorer_fixture import ScorerFixture


class ScorerFixtureTest(unittest.TestCase):
    def test_expected_roles_and_replies(self):
        fixture = ScorerFixture()
        body = {'model': 'gpt-5.1', 'reasoning_effort': 'none'}
        sim = fixture.responder('simulator')
        for done in (False, True):
            content = json.loads(sim('/v1/chat/completions', body)['choices'][0]['message']['content'])
            self.assertEqual(content['done'], done)
        judge = fixture.responder('judge')
        for prompt in ('You are an expert evaluator', 'You are evaluating whether'):
            judge('/v1/chat/completions', {**body, 'messages': [{'content': prompt}]})
        fixture.verify()
        with self.assertRaises(ValueError):
            sim('/v1/chat/completions', body)

    def test_rejects_unexpected_and_incomplete_requests(self):
        fixture = ScorerFixture()
        with self.assertRaises(ValueError):
            fixture.responder('judge')('/v1/chat/completions', {'model': 'other'})
        with self.assertRaises(ValueError):
            fixture.verify()
