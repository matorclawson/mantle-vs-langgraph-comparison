"""Script one stock simulator/judge exchange without provider services."""
import json


class ScorerFixture:
    """Fail closed on unexpected roles, models, prompts or extra requests."""

    def __init__(self):
        self.calls = {'simulator': [], 'judge': []}
        self.turns = ('How much is my current phone bill, and when is it due?',
                      "Thanks, that's all I needed.")

    def responder(self, role):
        if role not in self.calls:
            raise ValueError('Unknown scorer role')

        def respond(path, body):
            if (path != '/v1/chat/completions' or body.get('model') != 'gpt-5.1'
                    or body.get('reasoning_effort') != 'none' or body.get('stream') is True):
                raise ValueError('Unexpected scorer request')
            index = len(self.calls[role])
            if index >= 2:
                raise ValueError('Unexpected extra scorer request')
            if role == 'simulator':
                content = {'message': self.turns[index], 'done': index == 1}
            else:
                messages = body.get('messages')
                if not isinstance(messages, list) or len(messages) != 1 or not isinstance(messages[0], dict):
                    raise ValueError('Unexpected judge messages')
                prompt = messages[0].get('content')
                if not isinstance(prompt, str):
                    raise ValueError('Unexpected judge prompt')
                if prompt.startswith('You are evaluating whether'):
                    content = {'criteria': [{'criterion_index': i, 'verdict': 'passed',
                                              'reasoning': 'Scripted fixture.'} for i in range(1, 5)]}
                    kind = 'criteria'
                elif prompt.startswith('You are an expert evaluator'):
                    content = {'scale_metrics': {name: {'score': 5, 'reasoning': 'Scripted fixture.'}
                                                  for name in ('helpfulness', 'repair_quality', 'coherence', 'tone')},
                               'binary_metrics': {'task_completion': {'passed': True,
                                                                       'reasoning': 'Scripted fixture.'}},
                               'summary': 'Provider-free scripted qualification.'}
                    kind = 'quality'
                else:
                    raise ValueError('Unknown judge prompt')
                if kind in self.calls[role]:
                    raise ValueError('Duplicate judge prompt')
            self.calls[role].append(kind if role == 'judge' else index)
            return {'id': f'fixture-{role}-{index}', 'object': 'chat.completion', 'created': 0,
                    'model': 'gpt-5.1', 'usage': {'prompt_tokens': 20, 'completion_tokens': 8, 'total_tokens': 28},
                    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': json.dumps(content)},
                                 'finish_reason': 'stop'}]}
        return respond

    def verify(self):
        if self.calls['simulator'] != [0, 1] or set(self.calls['judge']) != {'criteria', 'quality'}:
            raise ValueError('Incomplete scripted scorer exchange')
