import json
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.llm_client import LLMClient, LLMError
import test_workspace_v2 as workspace_fixture


class ModelIsolationTests(unittest.TestCase):
    def setUp(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                request_body = handler.rfile.read(int(handler.headers['Content-Length']))
                self.received = json.loads(request_body)
                self.request_started.set()
                time.sleep(self.delay)
                if self.events is None:
                    frames = [json.dumps(self.payload if self.payload is not None else {'choices':[{'finish_reason':'stop','message':{'content':self.content}}],'usage':{'completion_tokens':5}}).encode()]
                else:
                    events = self.events(self.received) if callable(self.events) else self.events
                    frames = [b'data: ' + (json.dumps(e).encode() if isinstance(e, dict) else e) + b'\n\n' for e in events]
                try:
                    handler.send_response(self.http_status)
                    handler.send_header('Content-Length', str(sum(map(len, frames))))
                    if self.events is not None:
                        handler.send_header('Content-Type', 'text/event-stream')
                    handler.send_header('X-Request-ID','local-request-42');handler.send_header('Retry-After','0')
                    handler.end_headers()
                    time.sleep(self.body_delay)
                    for frame in frames:
                        handler.wfile.write(frame)
                        handler.wfile.flush()
                        time.sleep(self.frame_delay)
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
            def log_message(self,*args): pass
        self.delay=0
        self.body_delay=0
        self.events=None
        self.frame_delay=0
        self.content='{"findings":[]}'
        self.payload=None
        self.http_status=200
        self.request_started=threading.Event()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self): self.server.shutdown();self.server.server_close();self.thread.join()

    def test_model_request_returns_result_and_usage_through_isolated_worker(self):
        client=LLMClient(self.url,api_key='TEST_SECRET',model='fixture',isolate=True,timeout=5)
        self.assertEqual(client.extract_json('system','user'),{'findings':[]})
        self.assertEqual(client.calls[0]['usage']['completion_tokens'],5)
        self.assertNotIn('TEST_SECRET',json.dumps(client.calls))

    def test_assistant_text_decoding_survives_isolated_worker_boundary(self):
        self.content='Merhaba, tasarımı birlikte inceleyebiliriz.'
        client=LLMClient(self.url,model='fixture',isolate=True,timeout=5,response_kind='assistant')
        result=client.extract_json('system','user')
        self.assertEqual(result['answer'],self.content)
        self.assertEqual(result['commands'],[])
        self.assertEqual(client.calls[-1]['assistant_format'],'text')

    def test_native_worker_abort_becomes_error_instead_of_killing_parent(self):
        original=subprocess.Popen
        def crashed_worker(args,**kwargs):
            return original([getattr(sys,'_base_executable',sys.executable),'-c',"import sys,os; sys.stderr.write('OPENSSL_Uplink: no OPENSSL_Applink'); sys.stderr.flush(); os._exit(1)"],**kwargs)
        client=LLMClient(self.url,isolate=True,timeout=5)
        with patch('app.llm_client.subprocess.Popen',side_effect=crashed_worker):
            with self.assertRaises(LLMError) as caught: client.extract_json('s','u')
        self.assertEqual(caught.exception.code,'TLS_RUNTIME')
        self.assertEqual(client.calls[-1]['error_code'],'TLS_RUNTIME')

    def test_cancel_terminates_inflight_request_promptly(self):
        self.delay=3; cancel=threading.Event();timer=threading.Timer(.6,cancel.set);timer.start()
        client=LLMClient(self.url,isolate=True,timeout=10,cancel_event=cancel)
        start=time.monotonic()
        with self.assertRaises(LLMError) as caught: client.extract_json('s','u')
        timer.join();self.assertEqual(caught.exception.code,'CANCELLED');self.assertLess(time.monotonic()-start,2)
        self.assertEqual(client.calls[-1]['input_chars'],2)
        self.assertEqual(client.calls[-1]['failure_stage'],'waiting_response')
        self.assertNotIn('request',client.calls[-1])

    def test_total_deadline_stops_request_even_if_call_timeout_is_large(self):
        self.delay=3
        client=LLMClient(self.url,isolate=True,timeout=1000,deadline=time.monotonic()+.6)
        start=time.monotonic()
        with self.assertRaises(LLMError) as caught: client.extract_json('s','u')
        self.assertEqual(caught.exception.code,'TIME_BUDGET');self.assertLess(time.monotonic()-start,2)
        self.assertEqual(client.calls[-1]['input_chars'],2)
        self.assertIsNone(client.calls[-1].get('usage'))

    def test_deadline_preserves_http_status_and_request_id_when_body_stalls(self):
        self.body_delay = 4
        client = LLMClient(self.url, isolate=True, timeout=10, deadline=time.monotonic()+1.5,
                           response_kind='chat_text', max_tokens=65536)
        with self.assertRaises(LLMError) as caught:
            client.extract_json('system', 'complete document')
        self.assertEqual(caught.exception.code, 'TIME_BUDGET')
        self.assertFalse(self.received['stream'])
        self.assertEqual(self.received['max_tokens'], 65536)
        call = client.calls[-1]
        self.assertEqual(call['http_status'], 200)
        self.assertEqual(call['request_id'], 'local-request-42')
        self.assertEqual(call['failure_stage'], 'reading_response')
        self.assertLess(call['header_seconds'], call['seconds'])
        self.assertNotIn('http_seconds', call)
        self.assertIsNone(call['usage'])

    def test_socket_timeout_while_reading_body_is_not_reported_as_network_error(self):
        self.body_delay = 2
        client = LLMClient(self.url, timeout=.6)
        with self.assertRaises(LLMError) as caught:
            client.extract_json('system', 'user')
        self.assertEqual(caught.exception.code, 'TIMEOUT')
        self.assertEqual(client.calls[-1]['failure_stage'], 'reading_response')
        self.assertEqual(len(client.calls), 1)

    def test_gateway_timeout_is_distinct_from_the_application_deadline(self):
        self.http_status = 504
        client = LLMClient(self.url, isolate=True, timeout=5, deadline=time.monotonic()+5)
        with self.assertRaises(LLMError) as caught:
            client.extract_json('system', 'user')
        self.assertEqual(caught.exception.code, 'GATEWAY_TIMEOUT')
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[-1]['http_status'], 504)
        self.assertEqual(client.calls[-1]['failure_stage'], 'response_received')

    def test_stream_keeps_content_and_usage_separate_from_reasoning(self):
        self.events = [
            {'choices': [{'delta': {'reasoning_content': 'PRIVATE_REASONING'}}]},
            {'choices': [{'delta': {'content': '<thi'}}]},
            {'choices': [{'delta': {'content': 'nk>PRIVATE_INLINE</thi'}}]},
            {'choices': [{'delta': {'content': 'nk>Yanıt burada.'}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'prompt_tokens': 27, 'completion_tokens': 14,
                                      'completion_tokens_details': {'reasoning_tokens': 10}}}, b'[DONE]',
        ]
        client = LLMClient(self.url, isolate=True, timeout=5, response_kind='chat_text', stream_chat=True,
                           chat_template_kwargs={'enable_thinking': False}, thinking_token_budget=1024)
        self.assertEqual(client.extract_json('system', 'full document')['answer'], 'Yanıt burada.')
        self.assertTrue(self.received['stream'])
        self.assertTrue(self.received['stream_options']['include_usage'])
        self.assertEqual(self.received['chat_template_kwargs'], {'enable_thinking': False})
        self.assertEqual(self.received['thinking_token_budget'], 1024)
        call = client.calls[-1]
        self.assertEqual(call['usage']['completion_tokens_details']['reasoning_tokens'], 10)
        self.assertIn('first_reasoning_seconds', call)
        self.assertIn('first_content_seconds', call)
        self.assertNotIn('PRIVATE_REASONING', json.dumps(client.calls))
        self.assertNotIn('PRIVATE_INLINE', json.dumps(client.calls))

    def test_reasoning_budget_failure_is_reported_in_both_transport_modes(self):
        self.payload = {'choices': [{'message': {'reasoning': 'PRIVATE', 'content': None}, 'finish_reason': 'length'}]}
        for stream_chat in (False, True):
            with self.subTest(stream_chat=stream_chat):
                if stream_chat:
                    self.events = [{'choices': [{'delta': {'reasoning': 'PRIVATE'}}]},
                                   {'choices': [{'delta': {}, 'finish_reason': 'length'}]}, b'[DONE]']
                client = LLMClient(self.url, isolate=True, timeout=5, response_kind='chat_text', stream_chat=stream_chat)
                with self.assertRaises(LLMError) as caught:
                    client.extract_json('system', 'full document')
                call = client.calls[-1]
                self.assertEqual(caught.exception.code, 'REASONING_EXHAUSTED')
                self.assertEqual(call['finish_reason'], 'length')
                self.assertNotIn('first_content_seconds', call)
                self.assertNotIn('PRIVATE', json.dumps(client.calls))

    def test_idle_timeout_allows_stream_longer_than_single_gap_limit(self):
        self.frame_delay = .22
        self.events = [
            {'choices': [{'delta': {'reasoning_content': 'private'}}]},
            {'choices': [{'delta': {'content': '{"find'}}]},
            {'choices': [{'delta': {'content': 'ings":[]}'}, 'finish_reason': 'stop'}]},
            b'[DONE]',
        ]
        client = LLMClient(self.url, isolate=True, timeout=.4,
                           idle_timeout_only=True, stream_json=True)
        self.assertEqual(client.extract_json('system', 'user'), {'findings': []})
        self.assertGreater(client.calls[0]['seconds'], .4)

    def test_stream_ending_without_finish_reason_is_reported_as_interrupted(self):
        self.events = [{'choices': [{'delta': {'reasoning': 'PRIVATE'}}]}]
        client = LLMClient(self.url, isolate=True, timeout=5, response_kind='chat_text', stream_chat=True)
        with self.assertRaises(LLMError) as caught:
            client.extract_json('system', 'full document')
        self.assertEqual(caught.exception.code, 'STREAM_INTERRUPTED')
        self.assertIn('first_event_seconds', client.calls[-1])

    def test_stream_progress_survives_deadline_during_reasoning(self):
        self.events = [{'choices': [{'delta': {'reasoning': 'x'}}]},
                       {'choices': [{'delta': {'content': 'Yanıt'}, 'finish_reason': 'stop'}]}]
        self.frame_delay = 2
        client = LLMClient(self.url, isolate=True, timeout=5, deadline=time.monotonic()+1.5,
                           response_kind='chat_text', stream_chat=True)
        with self.assertRaises(LLMError) as caught:
            client.extract_json('system', 'full document')
        self.assertEqual(caught.exception.code, 'TIME_BUDGET')
        self.assertIn('first_reasoning_seconds', client.calls[-1])
        self.assertNotIn('first_content_seconds', client.calls[-1])
        self.assertIsNone(client.calls[-1]['usage'])

    def test_error_telemetry_and_usage_survive_worker_boundary(self):
        self.http_status=503
        self.payload={'error':{'code':'20.01','message':'internal engine busy'},'usage':{'prompt_tokens':89}}
        events=[]
        client=LLMClient(self.url,model='fixture',isolate=True,timeout=5,max_retries=0,on_progress=events.append)
        with self.assertRaises(LLMError): client.extract_json('s','u')
        self.assertEqual(len(client.calls),1)
        self.assertEqual(client.calls[-1]['provider_code'],'20.01')
        self.assertEqual(client.calls[-1]['usage']['prompt_tokens'],89)
        self.assertEqual(client.calls[-1]['request_id'],'local-request-42')
        self.assertTrue(events)


class ModelIsolationApiTests(unittest.TestCase):
    def setUp(self):
        ModelIsolationTests.setUp(self)
        workspace_fixture.WorkspaceApiTests.setUp(self)

    def tearDown(self):
        workspace_fixture.WorkspaceApiTests.tearDown(self)
        ModelIsolationTests.tearDown(self)

    def start_review(self):
        response=self.client.post(f"/api/projects/{self.p['id']}/review",json=dict(base_url=self.url,model='fixture',api_key='TEST_SECRET',timeout=10),headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()['id']

    def test_internal_profile_stream_option_reaches_the_assistant_job(self):
        self.events = [{'choices': [{'delta': {'content': 'Merhaba.'}, 'finish_reason': 'stop'}]}, b'[DONE]']
        uri = f"/api/projects/{self.p['id']}/assistant"
        response = self.client.post(uri, headers=self.headers, json={
            'version': self.p['version'], 'message': 'Kısaca açıkla.', 'profile': 'internal_example',
            'model': 'fixture', 'base_url': self.url, 'stream_chat': True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        job = self.wait_job(response.json()['id'])
        self.assertEqual(job['status'], 'completed', job)
        self.assertTrue(self.received['stream'])
        diagnostics = self.client.get(f"/api/jobs/{job['id']}/diagnostics").json()
        self.assertIn('first_content_seconds', diagnostics['transport_calls'][0])
        conversation = self.client.get(f"/api/projects/{self.p['id']}/conversation").json()
        self.assertEqual(conversation[-1]['result']['answer'], 'Merhaba.')

    def test_malformed_proposal_stops_after_one_http_request(self):
        self.content = '{"answer":'
        response = self.client.post(f"/api/projects/{self.p['id']}/assistant",
            headers=self.headers, json={
                'version': self.p['version'], 'message': 'Birim ekle',
                'mode': 'proposal', 'profile': 'internal_example', 'model': 'fixture',
                'base_url': self.url,
            })
        job = self.wait_job(response.json()['id'])
        self.assertEqual(job['error_code'], 'ASSISTANT_FORMAT')
        diagnostics = self.client.get(f"/api/jobs/{job['id']}/diagnostics").json()
        self.assertEqual(len(diagnostics['transport_calls']), 1)
        self.assertIn('"connections"', self.received['messages'][0]['content'])

    def test_incomplete_change_package_keeps_explanation_without_a_preview(self):
        self.content = ('{"answer":"Önce iki yerleşim seçeneğini karşılaştıralım.",'
                        '"commands":[{"action":"delete_component","id":"A"}')
        response = self.client.post(f"/api/projects/{self.p['id']}/assistant",
            headers=self.headers, json={
                'version': self.p['version'], 'message': 'Birim nereye konmalı, düşünelim.',
                'mode': 'proposal', 'profile': 'internal_example', 'model': 'fixture',
                'base_url': self.url,
            })
        self.assertEqual(response.status_code, 200, response.text)
        job = self.wait_job(response.json()['id'])
        self.assertEqual(job['status'], 'completed', job)
        turn = self.client.get(f"/api/projects/{self.p['id']}/conversation").json()[-1]
        self.assertEqual(turn['result']['answer'], 'Önce iki yerleşim seçeneğini karşılaştıralım.')
        self.assertEqual(turn['result']['commands'], [])
        self.assertIn('önizlemeye alınmadı', turn['result']['response_notice'])
        self.assertNotIn('preview', turn['result'])
        project = self.client.get(f"/api/projects/{self.p['id']}").json()
        self.assertEqual(project['version'], self.p['version'])
        self.assertEqual(project['state'], self.p['state'])

    def test_internal_profile_opens_document_using_streamed_architecture(self):
        source = self.root/'requirements.txt'
        source.write_text('G-1: Sayaç ölçümü kaydedecektir.', encoding='utf-8')
        assumption = 'Ölçümün saklama süresi açık bırakılmıştır.'
        body = json.dumps({'system_name': 'Ölçüm', 'components': [
            {'id': 'meter', 'name': 'Sayaç', 'evidence': [
                {'requirement_id': 'G-1', 'quote': 'Sayaç ölçümü kaydedecektir.'}
            ]}], 'connections': [], 'assumptions': [assumption]}, ensure_ascii=False)
        requests = []

        def events(payload):
            requests.append(payload)
            return [
                {'choices': [{'delta': {'content': '<think>PRIVATE</think>' + body}, 'finish_reason': 'stop'}]},
                b'[DONE]',
            ]

        self.events = events
        response = self.client.post('/api/analysis', headers=self.headers, json={
            'input_path': str(source), 'profile': 'internal_deepseek', 'two_pass': False,
            'model': 'local-fixture', 'base_url': self.url, 'timeout': 10,
        })
        self.assertEqual(response.status_code, 200, response.text)
        job = self.wait_job(response.json()['id'])
        self.assertEqual(job['status'], 'completed', job)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['reasoning_effort'], 'low')
        self.assertTrue(requests[0]['stream'])
        self.assertNotIn('temperature', requests[0])
        self.assertIn('Write every assumption\n    in Turkish', requests[0]['messages'][0]['content'])
        self.assertIn('SOURCE REQUIREMENTS', requests[0]['messages'][1]['content'])
        project = self.client.get('/api/projects/' + job['project_id']).json()
        self.assertEqual(project['state']['architecture']['components'][0]['name'], 'Sayaç')
        self.assertEqual([item['text'] for item in project['state']['assumption_records']], [assumption])
        diagnostics = self.client.get('/api/jobs/' + job['id'] + '/diagnostics').text
        self.assertNotIn('PRIVATE', diagnostics)
        from pathlib import Path
        record = Path(job['output_path'])/'run_record.json'
        saved = record.read_text(encoding='utf-8')
        self.assertNotIn('PRIVATE', saved)
        self.assertEqual(json.loads(saved)['metadata']['extraction_prompt_version'], 'whole-document')
        self.assertEqual(len(json.loads(diagnostics)['transport_calls']), 1)

    def test_adaptive_extraction_uses_profile_limit_and_resumes_remaining_groups(self):
        source = self.root/'resume.txt'
        source.write_text('\n'.join(f'G-{i}: Sayaç {i} ölçümü kaydedecektir.' for i in range(1, 5)), encoding='utf-8')
        observed = []
        pause = True

        def events(payload):
            prompt = payload['messages'][1]['content']
            if 'SOURCE REQUIREMENTS' in prompt:
                return [{'choices': [{'delta': {'content': '{'}, 'finish_reason': 'length'}]}, b'[DONE]']
            rows = json.loads(prompt.splitlines()[0].removeprefix('Source records: '))
            ids = [row['id'] for row in rows]
            observed.append((ids, payload['max_tokens'], payload['reasoning_effort']))
            self.http_status = 504 if pause and ids == ['G-4'] else 200
            answer = 'SYS | Ölçüm\n' + '\n'.join(
                f"UNIT | meter{row['id'][-1]} | Sayaç {row['id'][-1]} | component | {row['id']} | {row['text']}"
                for row in rows)
            return [{'choices': [{'delta': {'content': answer}, 'finish_reason': 'stop'}]}, b'[DONE]']

        self.events = events
        settings = {'profile': 'internal_deepseek', 'base_url': self.url, 'model': 'fixture',
                    'two_pass': False, 'request_timeout': 2, 'analysis_timeout': 0, 'max_tokens': 32000}
        start = self.client.post('/api/analysis', headers=self.headers, json={**settings, 'input_path': str(source)})
        self.assertEqual(start.status_code, 200, start.text)
        first = self.wait_job(start.json()['id'])
        self.assertEqual(first['status'], 'partial', first)
        self.assertTrue(first['can_resume_extraction'])
        self.assertEqual(first['timeout'], 0)
        self.assertEqual(first['request_timeout'], 2)
        self.assertNotIn('source_path', first)
        self.assertEqual(observed, [
            (['G-1', 'G-2', 'G-3'], 32000, 'low'),
            (['G-4'], 32000, 'low'),
        ])
        pause = False
        second = self.client.post('/api/analysis', headers=self.headers, json={**settings, 'resume_job_id': first['id']})
        self.assertEqual(second.status_code, 200, second.text)
        final = self.wait_job(second.json()['id'])
        self.assertEqual(final['status'], 'completed', final)
        self.assertFalse(final['can_resume_extraction'])
        self.assertEqual(observed[2:], [(['G-4'], 32000, 'low')])
        project = self.client.get('/api/projects/' + final['project_id']).json()
        self.assertEqual([c['name'] for c in project['state']['architecture']['components']],
                         [f'Sayaç {i}' for i in range(1, 5)])
        self.assertNotEqual(first['project_id'], final['project_id'])

    def wait_job(self,jid):
        end=time.monotonic()+5
        while time.monotonic()<end:
            job=self.client.get('/api/jobs/'+jid).json()
            if job['status'] not in ('running','queued'): return job
            time.sleep(.02)
        self.fail('Job did not finish')

    def test_api_survives_native_abort_and_preserves_design_and_retry(self):
        original=subprocess.Popen
        def crash(args,**kwargs):
            return original([getattr(sys,'_base_executable',sys.executable),'-c',"import sys,os; sys.stderr.write('OPENSSL_Uplink: no OPENSSL_Applink'); sys.stderr.flush(); os._exit(1)"],**kwargs)
        with patch('app.llm_client.subprocess.Popen',side_effect=crash):
            job=self.wait_job(self.start_review())
        self.assertEqual(job['status'],'failed',job)
        self.assertEqual(job['error_code'],'TLS_RUNTIME')
        self.assertTrue(job['can_retry_missing'])
        self.assertEqual(self.client.get('/api/instance').status_code,200)
        self.assertEqual(self.client.get('/api/projects/'+self.p['id']).json()['state'],self.p['state'])
        self.assertNotIn('TEST_SECRET',self.client.get('/api/jobs/'+job['id']+'/diagnostics').text)

    def test_authenticated_cancel_stops_request_and_next_review_can_complete(self):
        self.delay=3
        jid=self.start_review()
        self.assertTrue(self.request_started.wait(5))
        self.assertEqual(self.client.post('/api/jobs/'+jid+'/cancel',json={}).status_code,403)
        started=time.monotonic()
        cancelled=self.client.post('/api/jobs/'+jid+'/cancel',json={},headers=self.headers)
        self.assertTrue(cancelled.json()['cancel_requested'])
        job=self.wait_job(jid)
        self.assertLess(time.monotonic()-started,2)
        self.assertEqual(job['status'],'cancelled',job)
        self.assertTrue(job['can_retry_missing'])
        self.assertEqual(self.client.get('/api/projects/'+self.p['id']).json()['state'],self.p['state'])
        self.delay=0
        next_job=self.wait_job(self.start_review())
        self.assertEqual(next_job['status'],'completed',next_job)
        self.assertEqual(next_job['completed_sections'],1)

    def test_model_settings_above_previous_caps_reach_the_provider(self):
        self.content = '{"answer":"Tamam."}'
        response = self.client.post(f"/api/projects/{self.p['id']}/assistant", headers=self.headers,
            json=dict(version=self.p['version'], message='Tasarımı açıkla.', profile='internal_example',
                      model='local', base_url=self.url, timeout=3600, max_tokens=131072))
        self.assertEqual(response.status_code, 200, response.text)
        job = self.wait_job(response.json()['id'])
        self.assertEqual(job['status'], 'completed', job)
        self.assertEqual(job['timeout'], 3600)
        self.assertGreater(job['transport_calls'][0]['settings']['timeout'], 1800)
        self.assertEqual(self.received['max_tokens'], 131072)

    def test_failed_internal_assistant_keeps_usage_and_provider_details_in_job(self):
        self.http_status=503
        self.payload={'error':{'code':'20.01','message':'engine stopped Bearer TEST_SECRET'},'usage':{'prompt_tokens':17}}
        response=self.client.post(f"/api/projects/{self.p['id']}/assistant",headers=self.headers,
            json=dict(version=self.p['version'],message='Tasarımı açıkla.',profile='internal_example',
                      model='local',base_url=self.url,api_key='TEST_SECRET'))
        self.assertEqual(response.status_code,200,response.text)
        job=self.wait_job(response.json()['id'])
        self.assertEqual(job['status'],'failed',job)
        self.assertEqual(job['error_code'],'SERVICE_UNAVAILABLE')
        self.assertEqual(job['transport_attempts'],1)
        self.assertEqual(job['token_usage']['prompt_tokens'],17)
        self.assertIsNone(job['token_usage']['completion_tokens'])
        self.assertEqual(job['transport_calls'][-1]['http_status'],503)
        self.assertEqual(job['transport_calls'][-1]['provider_code'],'20.01')
        detail=self.client.get('/api/jobs/'+job['id']+'/diagnostics').text
        self.assertNotIn('TEST_SECRET',detail)
        self.assertEqual(self.client.get('/api/projects/'+self.p['id']).json()['state'],self.p['state'])
