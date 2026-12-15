import json
import unittest
from unittest.mock import Mock, patch

import requests

from app.llm_client import LLMClient, LLMError
from app.transport_diagnostics import summarize_calls, safe_calls, progress_snapshot, PROGRESS_PREFIX


class TransportDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.client=LLMClient('http://127.0.0.1:9988/v1',api_key='TEST_SECRET',model='internal',
                              max_retries=0,on_progress=self.events.append,extra_headers={'X-API-Key':'EXTRA_SECRET'})

    def response(self,status,data=None,text='upstream failed'):
        response=Mock(status_code=status,ok=status<400,headers={'x-request-id':'req-123'},text=text)
        if data is None: response.json.side_effect=ValueError('not json')
        else: response.json.return_value=data
        return response

    def test_error_response_keeps_reported_usage_provider_code_and_request_id(self):
        data={'error':{'code':'20.01','type':'capacity','message':'Busy Bearer TEST_SECRET EXTRA_SECRET'},
              'usage':{'prompt_tokens':234},'model':'internal-served'}
        with patch.object(self.client.session,'post',return_value=self.response(503,data)):
            with self.assertRaises(LLMError) as caught: self.client.extract_json('SYSTEM','Türkçe soru')
        self.assertEqual(caught.exception.code,'SERVICE_UNAVAILABLE')
        call=safe_calls(self.client.calls)[0]
        self.assertEqual(call['http_status'],503)
        self.assertEqual(call['provider_code'],'20.01')
        self.assertEqual(call['request_id'],'req-123')
        self.assertEqual(call['usage'],{'prompt_tokens':234})
        self.assertEqual(call['input_chars'],len('SYSTEMTürkçe soru'))
        self.assertEqual(call['input_utf8_bytes'],len('SYSTEMTürkçe soru'.encode()))
        self.assertIn(':9988/',call['settings']['endpoint'])
        self.assertEqual(self.events[0][0]['phase'],'waiting_response')
        serialized=json.dumps(summarize_calls(self.client.calls))
        for secret in ('TEST_SECRET','EXTRA_SECRET','Türkçe soru','SYSTEM'):
            self.assertNotIn(secret,serialized)

    def test_non_json_gateway_body_is_retained_bounded_and_redacted(self):
        with patch.object(self.client.session,'post',return_value=self.response(502,text='gateway api_key=TEST_SECRET '+'x'*5000)):
            with self.assertRaises(LLMError): self.client.extract_json('s','u')
        call=self.client.calls[-1]
        self.assertIn('gateway',call['provider_message'])
        self.assertNotIn('TEST_SECRET',call['provider_message'])
        self.assertLessEqual(len(call['provider_message']),4000)
        self.assertIsNone(summarize_calls(self.client.calls)['token_usage']['completion_tokens'])

    def test_http_200_provider_error_still_preserves_usage(self):
        data={'error':{'message':'engine stopped','code':'engine_error'},'usage':{'prompt_tokens':10,'completion_tokens':3}}
        with patch.object(self.client.session,'post',return_value=self.response(200,data)):
            with self.assertRaises(LLMError) as caught: self.client.extract_json('s','u')
        self.assertEqual(caught.exception.code,'PROVIDER_ERROR')
        self.assertEqual(self.client.calls[-1]['usage']['completion_tokens'],3)

    def test_timeout_records_input_and_phase_without_inventing_zero_usage(self):
        with patch.object(self.client.session,'post',side_effect=requests.exceptions.Timeout):
            with self.assertRaises(LLMError): self.client.extract_json('s','u')
        summary=summarize_calls(self.client.calls)
        self.assertEqual(summary['transport_calls'][0]['failure_stage'],'waiting_response')
        self.assertEqual(summary['transport_calls'][0]['input_chars'],2)
        self.assertEqual(summary['token_usage'],dict.fromkeys(('prompt_tokens','completion_tokens','total_tokens')))

    def test_network_exception_exposes_type_without_url_credentials(self):
        error=requests.exceptions.ConnectionError('Cannot connect to http://user:password@localhost/v1?token=TEST_SECRET')
        with patch.object(self.client.session,'post',side_effect=error):
            with self.assertRaises(LLMError): self.client.extract_json('s','u')
        call=safe_calls(self.client.calls)[0]
        self.assertEqual(call['exception_type'],'ConnectionError')
        self.assertIn('Cannot connect',call['transport_message'])
        self.assertNotIn('password',call['transport_message'])
        self.assertNotIn('TEST_SECRET',call['transport_message'])

    def test_missing_usage_partial_usage_and_real_zero_are_distinguished(self):
        summary=summarize_calls([{'usage':{'prompt_tokens':12,'completion_tokens':0}}, {'http_status':503}])
        self.assertEqual(summary['token_usage']['prompt_tokens'],12)
        self.assertEqual(summary['token_usage']['completion_tokens'],0)
        self.assertIsNone(summary['token_usage']['total_tokens'])
        self.assertEqual(summary['token_usage_coverage']['completion_tokens'],1)
        self.assertEqual(summary['transport_attempts'],2)

    def test_retry_attempts_are_preserved_and_not_counted_as_full_usage(self):
        self.client.max_retries=1
        responses=[self.response(503,{'error':{'message':'busy'}}),
                   self.response(200,{'choices':[{'message':{'content':'{"ok":true}'}}],
                                      'usage':{'prompt_tokens':5,'completion_tokens':2}})]
        with patch.object(self.client.session,'post',side_effect=responses),patch('app.llm_client.time.sleep'):
            self.assertEqual(self.client.extract_json('s','u'),{'ok':True})
        summary=summarize_calls(self.client.calls)
        self.assertEqual(summary['transport_attempts'],2)
        self.assertEqual(summary['token_usage_coverage']['prompt_tokens'],1)
        self.assertEqual(summary['transport_calls'][0]['phase'],'retry_wait')

    def test_progress_ignores_raw_stderr_and_unfinished_snapshot(self):
        snapshot=[{'phase':'waiting_response','input_chars':100,'request':{'secret':'HIDDEN'},'headers':{'Authorization':'HIDDEN'}}]
        text='native log\n'+PROGRESS_PREFIX+json.dumps(snapshot)+'\n'+PROGRESS_PREFIX+'[{'
        result=progress_snapshot(text.encode())
        self.assertEqual(result[0]['input_chars'],100)
        self.assertNotIn('HIDDEN',json.dumps(result))


if __name__=='__main__': unittest.main()
