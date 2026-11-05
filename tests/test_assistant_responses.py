"""Real response decoding and bounded recovery, independent of a live provider."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from app.assistant_response import AssistantFormatError, parse_assistant_content
from app.llm_client import LLMClient, LLMError
from app.workspace_assistant import run_assistant, validate_answer


class AssistantResponseTests(unittest.TestCase):
    def setUp(self):
        self.project = {'state': {'source_catalog': [{'requirement_id': 'G-01', 'text': 'A, B ile haberleşir.'}]},
                        'original': {'source_catalog': []}}
        self.client = LLMClient('https://example.test/v1', api_key='TEST_SECRET',
                                model='fixture', response_kind='assistant')
        self.diagnostics = []

    def response(self, content, finish='stop'):
        response = Mock(status_code=200, ok=True, headers={})
        response.json.return_value = {'choices': [{'message': {'content': content}, 'finish_reason': finish}]}
        return response

    def run_reply(self, **kwargs):
        return run_assistant(self.client, 'USER REQUEST\nTasarımı açıkla.', self.project,
                             'chat', self.diagnostics, **kwargs)

    def test_plain_chat_is_visible_but_never_becomes_an_edit(self):
        with patch.object(self.client.session, 'post', return_value=self.response('Merhaba, hangi bağlantıyı inceleyelim?')) as post:
            result = self.run_reply()
        self.assertEqual(result['answer'], 'Merhaba, hangi bağlantıyı inceleyelim?')
        self.assertEqual(result['commands'], [])
        self.assertEqual(result['citations'], [])
        self.assertIn('düz metin', result['response_notice'])
        self.assertEqual(post.call_count, 1)

    def test_json_envelopes_preserve_command_payload_exactly(self):
        raw = {'answer': 'Öneriyi inceleyin.', 'commands': [{'action': 'delete_source', 'id': 'G-01', 'value': {}}]}
        body = json.dumps(raw)
        for text in (body, '\ufeff' + body, f'```json\n{body}\n```',
                     f'Yanıt:\n```json\n{body}\n```\nÖnizleyin.', f'Yanıt: {body} Önizleyin.',
                     f'{body}\nÖnizleyin.'):
            with self.subTest(text=text):
                parsed, _ = parse_assistant_content(text)
                self.assertEqual(parsed, raw)

    def test_markdown_source_labels_in_plain_text_are_not_json_arrays(self):
        value, kind = parse_assistant_content('Kaynak [G-01] ile [belge](https://example.test) karşılaştırılmalı.')
        self.assertEqual(kind, 'text')
        self.assertIn('[G-01]', value['answer'])
        self.assertEqual(value['commands'], [])

    def test_null_optional_arrays_are_empty_but_objects_are_not_coerced(self):
        result = validate_answer({'answer': 'Açıklama', 'commands': None, 'citations': None}, self.project, 'chat')
        self.assertEqual(result['commands'], [])
        self.assertEqual(result['citations'], [])
        with self.assertRaises(ValueError):
            validate_answer({'answer': 'Açıklama', 'commands': {'action': 'delete_source'}}, self.project, 'chat')

    def test_incomplete_ambiguous_and_nonobject_json_are_not_text_fallbacks(self):
        for text in ('{"answer":"Eksik", "commands":[{}]', 'Yanıt: {"answer":',
                     'Yanıt: {"answer":"A"} {"answer":"B"}', '[]', 'true',
                     'Yanıt: [{"answer":"A"}]',
                     '```json\n{"answer":"Eksik"}', '"Yalnızca JSON dizesi"',
                     '```json\n{"answer":"A"}\n```\n```json\n{}\n```'):
            with self.subTest(text=text), self.assertRaises(AssistantFormatError):
                parse_assistant_content(text)

    def test_thinking_is_removed_and_never_used_as_the_answer(self):
        value, kind = parse_assistant_content('<think>Özel düşünme</think>Son yanıt')
        self.assertEqual(value['answer'], 'Son yanıt')
        self.assertEqual(kind, 'text')
        for text in ('<think>Özel düşünme', '<think>Özel düşünme</think>'):
            with self.subTest(text=text), self.assertRaises(AssistantFormatError) as caught:
                parse_assistant_content(text)
            self.assertEqual(caught.exception.code, 'EMPTY_CONTENT')

    def test_invalid_json_and_wrong_schema_get_one_format_correction(self):
        for bad in ('{"answer":', '{"findings":[]}', '{"answer":"   "}'):
            with self.subTest(bad=bad):
                self.diagnostics.clear()
                with patch.object(self.client.session, 'post', side_effect=[
                        self.response(bad), self.response('{"answer":"Geçerli yanıt","commands":[],"citations":[]}')]) as post:
                    result = self.run_reply()
                self.assertEqual(result['answer'], 'Geçerli yanıt')
                self.assertEqual(post.call_count, 2)
                messages = post.call_args.kwargs['json']['messages']
                self.assertIn('FORMAT CORRECTION', messages[1]['content'])
                self.assertIn('Tasarımı açıkla.', messages[1]['content'])
                self.assertNotIn('TEST_SECRET', json.dumps(self.diagnostics))

    def test_two_invalid_replies_stop_with_assistant_specific_error(self):
        with patch.object(self.client.session, 'post', return_value=self.response('{"findings":[]}')) as post:
            with self.assertRaises(LLMError) as caught:
                self.run_reply()
        self.assertEqual(caught.exception.code, 'ASSISTANT_FORMAT')
        self.assertEqual(post.call_count, 2)
        self.assertEqual(len(self.diagnostics), 2)
        self.assertIn({'field': 'answer', 'type': 'missing'}, self.diagnostics[0]['fields'])

    def test_bad_quote_is_not_silently_dropped_or_format_retried(self):
        raw = {'answer': 'Belgede yazıyor.', 'citations': [{'source_id': 'G-01', 'quote': 'Uydurma'}]}
        with patch.object(self.client.session, 'post', return_value=self.response(json.dumps(raw))) as post:
            with self.assertRaises(LLMError) as caught:
                self.run_reply()
        self.assertEqual(caught.exception.code, 'QUOTE_MISMATCH')
        self.assertEqual(post.call_count, 1)

    def test_truncation_and_http_errors_are_not_format_retried(self):
        unauthorized = self.response(''); unauthorized.status_code = 401; unauthorized.ok = False
        for response, code in ((self.response('{"answer":', finish='length'), 'TRUNCATED'),
                               (unauthorized, 'AUTHENTICATION')):
            with self.subTest(code=code), patch.object(self.client.session, 'post', return_value=response) as post:
                with self.assertRaises(LLMError) as caught:
                    self.run_reply()
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(post.call_count, 1)

    def test_cancel_between_attempts_prevents_another_model_call(self):
        cancel = threading.Event()
        def response(*args, **kwargs):
            cancel.set()
            return self.response('{"answer":')
        with patch.object(self.client.session, 'post', side_effect=response) as post:
            with self.assertRaises(LLMError) as caught:
                self.run_reply(cancel_event=cancel)
        self.assertEqual(caught.exception.code, 'CANCELLED')
        self.assertEqual(post.call_count, 1)

    def test_expired_total_budget_prevents_another_model_call(self):
        with patch('app.workspace_assistant.time.monotonic', side_effect=[10, 12]), \
                patch.object(self.client.session, 'post', return_value=self.response('{"answer":')) as post:
            # llm_client shares the time module, so mock its transport clock separately.
            with patch.object(self.client, 'extract_json', side_effect=LLMError('INVALID_JSON', 'bad')) as extract:
                with self.assertRaises(LLMError) as caught:
                    self.run_reply(deadline=11)
        self.assertEqual(caught.exception.code, 'TIME_BUDGET')
        self.assertEqual(extract.call_count, 1)
        post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
