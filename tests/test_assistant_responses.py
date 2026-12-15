"""Real response decoding and bounded recovery, independent of a live provider."""
import json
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

    def response(self, content, finish='stop'):
        response = Mock(status_code=200, ok=True, headers={})
        response.json.return_value = {'choices': [{'message': {'content': content}, 'finish_reason': finish}]}
        return response

    def run_reply(self, mode='proposal'):
        self.client.response_kind = 'chat_text' if mode == 'chat' else 'assistant'
        return run_assistant(self.client, 'USER REQUEST\nTasarımı açıkla.', self.project, mode)

    def test_chat_keeps_punctuation_and_uses_one_plain_text_request(self):
        content = 'Bağlam [1, 2] ve {X} için **TID-01** maddesine bakın.'
        self.client.json_mode = True
        with patch.object(self.client.session, 'post', return_value=self.response(content)) as post:
            result = self.run_reply('chat')
        self.assertEqual(result, {'answer': content, 'commands': [], 'citations': []})
        self.assertEqual(post.call_count, 1)
        payload = post.call_args.kwargs['json']
        self.assertNotIn('response_format', payload)
        self.assertNotIn('upsert_source', payload['messages'][0]['content'])

    def test_chat_recovers_text_from_broken_envelope_and_ignores_commands(self):
        for content in (
            '{"answer":"Tasarımı açıklıyorum.","commands":[',
            '{"commands":[{"action":"delete_source","id":"G-01"}],"answer":"Tasarımı açıklıyorum."}',
        ):
            with self.subTest(content=content), patch.object(self.client.session, 'post', return_value=self.response(content)) as post:
                result = self.run_reply('chat')
                self.assertEqual(result, {'answer': 'Tasarımı açıklıyorum.', 'commands': [], 'citations': []})
                post.assert_called_once()

    def test_chat_displays_partial_text_without_retrying(self):
        with patch.object(self.client.session, 'post',
                          return_value=self.response('<think>hidden</think>İlk bölüm.', finish='length')) as post:
            result = self.run_reply('chat')
        self.assertEqual(result['answer'], 'İlk bölüm.')
        self.assertIn('çıktı sınırına', result['response_notice'])
        post.assert_called_once()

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

    def test_compact_format_is_the_only_request_even_for_plain_text(self):
        with patch.object(self.client.session, 'post', return_value=self.response('Ölçüm aktarılabilir.')) as post:
            result = self.run_reply()
        post.assert_called_once()
        system = post.call_args.kwargs['json']['messages'][0]['content']
        self.assertIn('"connections"', system)
        self.assertEqual(result['answer'], 'Ölçüm aktarılabilir.')
        self.assertEqual(result['commands'], [])

    def test_clarification_or_quote_mismatch_does_not_trigger_repair(self):
        with patch.object(self.client.session, 'post', return_value=self.response('Hedef birim hangisi?')) as post:
            result = run_assistant(self.client, 'Bağla', self.project, 'proposal')
            self.assertEqual(result['commands'], [])
            post.assert_called_once()
        bad = dict(answer='Öneri', citations=[dict(source_id='G-01', quote='yanlış')])
        with patch.object(self.client.session, 'post', return_value=self.response(json.dumps(bad))) as post:
            with self.assertRaises(LLMError) as caught:
                run_assistant(self.client, 'Bağla', self.project, 'proposal')
            self.assertEqual(caught.exception.code, 'QUOTE_MISMATCH')
            post.assert_called_once()

    def test_invalid_proposals_fail_after_one_attempt(self):
        for bad in ('{"answer":', '{"findings":[]}', '{"answer":"   "}'):
            with self.subTest(bad=bad):
                with patch.object(self.client.session, 'post', return_value=self.response(bad)) as post:
                    with self.assertRaises(LLMError) as caught:
                        self.run_reply()
                self.assertEqual(caught.exception.code, 'ASSISTANT_FORMAT')
                post.assert_called_once()

    def test_invalid_command_shape_keeps_only_the_valid_answer(self):
        raw = {'answer': 'Seçenekleri tartışabiliriz.', 'commands': {'action': 'delete_source'}}
        with patch.object(self.client.session, 'post', return_value=self.response(json.dumps(raw))) as post:
            result = self.run_reply()
        self.assertEqual(result['answer'], raw['answer'])
        self.assertEqual(result['commands'], [])
        self.assertIn('önizlemeye alınmadı', result['response_notice'])
        post.assert_called_once()

    def test_ambiguous_proposal_cannot_recover_as_a_single_answer(self):
        body = '{"answer":"Birinci açıklama"} {"answer":"İkinci açıklama"}'
        with patch.object(self.client.session, 'post', return_value=self.response(body)):
            with self.assertRaises(LLMError) as caught:
                self.run_reply()
        self.assertEqual(caught.exception.code, 'ASSISTANT_FORMAT')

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

if __name__ == '__main__':
    unittest.main()
