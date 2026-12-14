'''Check the model and JSON contract sent by the fetch scorer.'''

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from GetNewsAPI.tests.environment_isolation import install_test_environment

install_test_environment()

import fetcher


class FetchScoringModelTests(unittest.TestCase):
    def test_request_model_and_scored_result(self) -> None:
        '''Exercise the real request builder and parser with a mocked HTTP response.'''
        url = 'https://example.test/bitcoin'
        scores = {'url': url, 'gpt_importance': 0.8, 'is_breaking': 1}
        for setting, expected in (
            (None, 'gpt-5.6-luna'),
            ('  ', 'gpt-5.6-luna'),
            (' gpt-6.1-terra ', 'gpt-6.1-terra'),
        ):
            with self.subTest(setting=setting), patch.dict(os.environ), patch.object(fetcher._session, 'post') as post:
                if setting is None:
                    os.environ.pop('FETCH_SCORING_MODEL', None)
                else:
                    os.environ['FETCH_SCORING_MODEL'] = setting
                post.return_value.json.return_value = {
                    'choices': [{'message': {'content': json.dumps({'items': [scores]})}}],
                }

                result = fetcher.ai_score_batch([{'canonical_url': url}])

                self.assertEqual(result, {url: {'gpt_importance': 0.8, 'is_breaking': 1}})
                post.assert_called_once()
                self.assertEqual(post.call_args.args, ('https://api.openai.com/v1/chat/completions',))
                payload = post.call_args.kwargs['json']
                self.assertEqual(payload['model'], expected)
                self.assertEqual(payload['reasoning_effort'], 'low')
                self.assertNotIn('temperature', payload)
                self.assertEqual(payload['response_format'], {'type': 'json_object'})
                prompt = json.loads(payload['messages'][1]['content'])
                self.assertEqual(prompt['items'][0]['url'], url)
                self.assertIn('"items"', prompt['instruction'])
