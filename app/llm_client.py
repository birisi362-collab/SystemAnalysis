"""Bounded OpenAI-compatible transport. No automatic model/provider substitution."""
from copy import copy
import hashlib
import json
import os
import re
import time
import subprocess
import sys
import sysconfig
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import requests
from urllib3.exceptions import ReadTimeoutError
from .assistant_response import (AssistantFormatError, chat_answer, parse_assistant_content,
                                 recover_proposal_answer, visible_text)
from .chat_stream import collect_chat
from .transport_diagnostics import safe_calls, safe_usage, redact_text, progress_snapshot

class LLMError(RuntimeError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)

class LLMClient:
    def __init__(self, base_url, api_key='', model='', timeout=180, json_mode=False,
                 extra_headers=None, ca_bundle=None, verify_ssl=True, max_tokens=8192,
                 include_reasoning=None, chat_completions_path='/chat/completions',
                 chat_completions_url=None, max_retries=1, isolate=False, cancel_event=None, deadline=None,
                 response_kind='json', on_progress=None, stream_chat=False, stream_include_usage=True,
                 chat_template_kwargs=None, thinking_token_budget=None, reasoning_effort=None,
                 temperature=0, stream_json=False, two_stage_extraction=False,
                 extraction_stage=None, idle_timeout_only=False, adaptive_extraction=False, **kwargs):
        self.base_url=base_url.strip().rstrip('/'); self.api_key=api_key.strip(); self.model=model.strip()
        self.timeout=timeout; self.json_mode=json_mode; self.max_tokens=max_tokens
        self.extra_headers={k:v for k,v in (extra_headers or {}).items() if v}
        self.ca_bundle=ca_bundle; self.verify_ssl=verify_ssl; self.include_reasoning=include_reasoning
        self.chat_completions_path=chat_completions_path; self.chat_completions_url=chat_completions_url
        self.max_retries=max_retries; self.calls=[]
        self.isolate=isolate; self.cancel_event=cancel_event; self.deadline=deadline
        self.response_kind=response_kind
        self.stream_chat=stream_chat
        self.stream_json=stream_json
        self.stream_response=stream_chat if response_kind == 'chat_text' else stream_json
        self.temperature=temperature
        self.two_stage_extraction=two_stage_extraction
        self.extraction_stage=extraction_stage
        self.idle_timeout_only=idle_timeout_only
        self.adaptive_extraction=adaptive_extraction
        # Count source characters, independent of the provider's output token budget.
        self.whole_document_chars = kwargs.get('whole_document_chars', 12000 if 'nemotron' in self.model.lower() else 3000)
        if type(self.whole_document_chars) is not int or self.whole_document_chars < 0:
            raise ValueError('whole_document_chars must be a non-negative integer')
        self.whole_review_chars = kwargs.get('whole_review_chars')
        if self.whole_review_chars is not None and (type(self.whole_review_chars) is not int or self.whole_review_chars < 0):
            raise ValueError('whole_review_chars must be a non-negative integer')
        self.scoped_review = kwargs.get("scoped_review", "deepseek" in self.model.lower())
        self.scoped_extraction = kwargs.get("scoped_extraction", self.scoped_review)
        self.stream_include_usage=stream_include_usage
        self.thinking_options={key: value for key, value in (
            ('chat_template_kwargs', chat_template_kwargs), ('thinking_token_budget', thinking_token_budget),
            ('reasoning_effort', reasoning_effort),
        ) if value is not None}
        self.on_progress=on_progress
        self.session=requests.Session()

    @property
    def verify(self):
        return self.ca_bundle or True if self.verify_ssl else False

    @property
    def chat_url(self):
        return self.chat_completions_url or self.base_url + '/' + self.chat_completions_path.lstrip('/')

    def settings(self):
        url=urlsplit(self.chat_url)
        host=url.hostname or ''
        if ':' in host: host='['+host+']'
        if url.port: host+=':'+str(url.port)
        return dict(model=self.model, endpoint=urlunsplit((url.scheme,host,url.path,'','')),
                    timeout=self.timeout, json_mode=self.json_mode, max_tokens=self.max_tokens,
                    max_retries=self.max_retries, temperature=self.temperature, include_reasoning=self.include_reasoning,
                    tls_verified=self.verify_ssl, stream=self.stream_response,
                    extraction_stage=self.extraction_stage, reasoning_effort=self.thinking_options.get('reasoning_effort'))

    def _notify(self):
        if self.on_progress:
            self.on_progress(safe_calls(self.calls))

    def _input_metrics(self, system, user):
        return dict(system_chars=len(system), user_chars=len(user), input_chars=len(system)+len(user),
                    input_utf8_bytes=len((system+user).encode('utf-8')))

    def extract_stage(self, system, user, *, stage, retry=False, token_limit=None):
        """Keep per-stage settings local while collecting every call in the same job."""
        request = copy(self)
        request.extraction_stage = stage
        if stage == 'notes':
            request.response_kind = 'chat_text'
            request.stream_chat = self.stream_json
            request.stream_response = request.stream_chat
        elif stage == 'format':
            request.response_kind = 'json'
            request.stream_response = self.stream_json
            request.thinking_options = {'reasoning_effort': 'none'}
            request.include_reasoning = None
            request.max_tokens = min(self.max_tokens, 4096 if retry else 2048)
        else:
            raise ValueError('Unknown first architecture stage.')
        if token_limit is not None:
            request.max_tokens = min(request.max_tokens, token_limit)
        try:
            return request.extract_json(system, user)
        finally:
            self.calls = request.calls

    def extract_json(self, system_prompt, user_prompt):
        if self.isolate:
            return self._isolated_json(system_prompt,user_prompt)
        payload=dict(model=self.model,max_tokens=self.max_tokens,
                     messages=[dict(role='system',content=system_prompt),dict(role='user',content=user_prompt)],stream=self.stream_response)
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        payload.update(self.thinking_options)
        if self.stream_response and self.stream_include_usage:
            payload['stream_options'] = {'include_usage': True}
        if self.json_mode and self.response_kind != 'chat_text':
            payload['response_format'] = {'type':'json_object'}
        if self.include_reasoning is not None: payload['reasoning']={'enabled':self.include_reasoning}
        secrets=[self.api_key,*self.extra_headers.values()]
        headers={'Content-Type':'application/json',**self.extra_headers}
        if self.api_key: headers['Authorization']='Bearer '+self.api_key
        # Explain invalid copied settings without disclosing header values or credentials.
        for name, value in headers.items():
            label = 'API anahtarı' if name.lower() == 'authorization' else 'Ek HTTP başlığı'
            try:
                name.encode('ascii')
                value.encode('ascii' if name.lower() == 'authorization' else 'latin-1')
            except (UnicodeEncodeError, AttributeError) as exc:
                raise LLMError('INVALID_HEADER',label+' geçersiz karakter içeriyor. Değeri sağlayıcıdan yeniden kopyalayın; açıklama metni eklemeyin.') from exc
            if any(c in name+value for c in '\r\n'):
                raise LLMError('INVALID_HEADER',label+' satır sonu içeriyor. Tek satırlık değeri yeniden girin.')
        for attempt in range(self.max_retries+1):
            record={'attempt':attempt+1,'settings':self.settings(), 'request':payload.copy(),
                    'started_at':datetime.now(timezone.utc).isoformat(), 'phase':'waiting_response',
                    **self._input_metrics(system_prompt,user_prompt)}
            self.calls.append(record); start=time.monotonic()
            self._notify()
            response = None
            try:
                # Return after HTTP headers in both transport modes.
                response=self.session.post(self.chat_url,headers=headers,json=payload,timeout=self.timeout,
                                           verify=self.verify,stream=True)
                record.update(http_status=response.status_code, header_seconds=round(time.monotonic()-start,3),
                              phase='reading_response')
                for header in ('x-request-id','request-id','x-correlation-id','traceparent'):
                    value=response.headers.get(header)
                    if isinstance(value,str) and value:
                        record['request_id']=redact_text(value,secrets,200);break
                self._notify()
                event_stream = self.stream_response and response.ok and 'text/event-stream' in response.headers.get('Content-Type', '').lower()
                if event_stream:
                    record['phase'] = 'reading_stream'
                    self._notify()
                    try:
                        data = collect_chat(response, record, start, self._notify, secrets)
                    except (ValueError, AttributeError, TypeError) as exc:
                        raise LLMError('RESPONSE_FORMAT', 'Malformed chat completion event stream.') from exc
                    if data is None:
                        raise LLMError('STREAM_INTERRUPTED', 'The event stream ended before the final completion.')
                else:
                    try: data=response.json()
                    except ValueError: data=None
                record.update(http_seconds=round(time.monotonic()-start,3), phase='response_received')
                # Error responses may carry usage, model and provider codes too.
                if isinstance(data,dict):
                    record['usage']=safe_usage(data.get('usage'))
                    for source,target in (('model','served_model'),('provider','provider')):
                        if isinstance(data.get(source),str): record[target]=redact_text(data[source],secrets,200)
                    error=data.get('error')
                    details=error if isinstance(error,dict) else data
                    for key in ('code','type'):
                        value=details.get(key)
                        if isinstance(value,(str,int,float)):
                            record['provider_'+key]=redact_text(value,secrets,200)
                if isinstance(data, dict) and data.get('error'):
                    error = data['error']
                    explanation = error.get('message', '') if isinstance(error, dict) else str(error)
                    if isinstance(explanation, str):
                        record['provider_message'] = redact_text(explanation,secrets)
                if not response.ok and not record.get('provider_message'):
                    record['provider_message']=redact_text(response.text,secrets)
                self._notify()
                if response.status_code in (400, 413, 422) and (
                    response.status_code == 413 or record.get('provider_code') == 'context_length_exceeded'
                    or 'maximum context length' in record.get('provider_message', '').lower()
                ):
                    raise LLMError('CONTEXT_LIMIT', 'İstek modelin giriş bağlamı sınırını aştı.')
                if response.status_code == 504:
                    raise LLMError('GATEWAY_TIMEOUT', 'HTTP 504: model gateway timed out. The request was not retried.')
                if response.status_code == 429 and 'free-models-per-day' in record.get('provider_message', '').lower():
                    raise LLMError('RATE_LIMIT', 'Sağlayıcının günlük ücretsiz istek kotası doldu. Otomatik tekrar durduruldu.')
                if response.status_code in (429,500,502,503):
                    if attempt < self.max_retries:
                        try: delay=float(response.headers.get('Retry-After',2**attempt))
                        except ValueError: delay=2**attempt
                        if delay <= 30:
                            record.update(error_code='RETRYABLE_HTTP',phase='retry_wait',retry_delay_seconds=max(0,delay)); self._notify(); time.sleep(max(0,delay)); continue
                    raise LLMError('RATE_LIMIT' if response.status_code==429 else 'SERVICE_UNAVAILABLE',f'HTTP {response.status_code}: model service or gateway rejected the request; inspect the provider response.')
                if response.status_code in (400,422) and 'response_format' in payload and attempt < self.max_retries:
                    body=response.text.lower()
                    if 'response_format' in body or 'json_object' in body:
                        record['error_code']='JSON_MODE_UNSUPPORTED'; payload=dict(payload);payload.pop('response_format');continue
                if not response.ok:
                    code={401:'AUTHENTICATION',403:'ACCESS_DENIED',404:'ENDPOINT_OR_MODEL',400:'REQUEST_FORMAT',422:'REQUEST_FORMAT'}.get(response.status_code,'HTTP_ERROR')
                    raise LLMError(code,f'HTTP {response.status_code} ({code}); check endpoint, model, account permissions and request settings.')
                if not isinstance(data,dict): raise LLMError('RESPONSE_FORMAT','Provider response is not a JSON object.')
                if data.get('error'): raise LLMError('PROVIDER_ERROR','Provider returned an error inside a successful HTTP response.')
                # Never record headers, credentials, or hidden reasoning. Keep final output + usage.
                choices=data.get('choices') or []
                if not isinstance(choices, list):
                    raise LLMError('RESPONSE_FORMAT', 'Provider returned invalid completion choices.')
                choice=choices[0] if choices else {}
                if not isinstance(choice, dict):
                    raise LLMError('RESPONSE_FORMAT', 'Provider returned an invalid completion choice.')
                record.update(finish_reason=choice.get('finish_reason'),phase='parsing_response')
                self._notify()
                message=choice.get('message') or {}
                if not isinstance(message, dict):
                    raise LLMError('RESPONSE_FORMAT', 'Provider returned an invalid completion message.')
                truncated = choice.get('finish_reason') == 'length'
                usage = record.get('usage') or {}
                reasoning = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens')
                completion = usage.get('completion_tokens', 0)
                content = message.get('content')
                text = content.strip() if isinstance(content, str) else content
                only_hidden_text = isinstance(text, str) and text.startswith('<think>') and not text.partition('</think>')[2].strip()
                if truncated and (not text or only_hidden_text) and (
                    only_hidden_text or message.get('reasoning') or message.get('reasoning_content')
                    or 'first_reasoning_seconds' in record or (reasoning and reasoning >= completion > 0)
                ):
                    raise LLMError('REASONING_EXHAUSTED', 'The model reached the token limit before producing a visible answer.')
                if self.response_kind != 'chat_text':
                    if isinstance(content, str) and content.strip().lstrip('\ufeff').startswith('<think>'):
                        try:
                            content = visible_text(content)
                        except AssistantFormatError as exc:
                            raise LLMError(exc.code, str(exc)) from exc
                        message['content'] = content
                    record['response']={'content':content,'tool_calls':message.get('tool_calls')}
                if truncated and self.response_kind != 'chat_text':
                    raise LLMError('TRUNCATED','Output token limit reached; increase max_tokens or reduce document size.')
                if self.response_kind == 'chat_text':
                    try:
                        answer = chat_answer(self._extract_content(data, allow_tool_calls=False))
                    except (AssistantFormatError, LLMError) as exc:
                        code = 'TRUNCATED' if truncated and exc.code == 'EMPTY_CONTENT' else exc.code
                        raise LLMError(code, str(exc)) from exc
                    record['phase'] = 'completed'
                    return {'answer': answer, 'partial': truncated}
                content=self._extract_content(data)
                if self.response_kind == 'assistant':
                    try:
                        result, record['assistant_format'] = parse_assistant_content(content)
                    except AssistantFormatError as exc:
                        try:
                            answer = recover_proposal_answer(content) if exc.code == 'INVALID_JSON' else None
                        except AssistantFormatError:
                            answer = None
                        if answer is None:
                            raise LLMError(exc.code, str(exc)) from exc
                        result = {'answer': answer, 'citations': [], 'commands': []}
                        record['assistant_format'] = 'answer_only'
                    record['phase']='completed';return result
                result=self._parse_json(content)
                record['phase']='completed';return result
            except requests.exceptions.SSLError as exc:
                record.update(exception_type=type(exc).__name__,transport_message=redact_text(str(exc),secrets))
                record['error_code']='TLS'; raise LLMError('TLS','Certificate verification failed. Configure approved CA bundle.') from exc
            except requests.exceptions.Timeout as exc:
                record.update(exception_type=type(exc).__name__,transport_message=redact_text(str(exc),secrets))
                record['error_code']='TIMEOUT'; raise LLMError('TIMEOUT','Request timed out. No automatic retry to avoid duplicate inference.') from exc
            except requests.exceptions.RequestException as exc:
                record.update(exception_type=type(exc).__name__,transport_message=redact_text(str(exc),secrets))
                if isinstance(exc, requests.exceptions.ConnectionError) and exc.args and isinstance(exc.args[0], ReadTimeoutError):
                    record['error_code']='TIMEOUT'; raise LLMError('TIMEOUT','Response body timed out.') from exc
                record['error_code']='NETWORK'; raise LLMError('NETWORK','Network request failed.') from exc
            except LLMError as exc:
                record['error_code']=exc.code; raise
            finally:
                if response is not None:
                    response.close()
                record['seconds']=round(time.monotonic()-start,3)
                if record.get('error_code') and record['phase']!='retry_wait':
                    record['failure_stage']=record['phase'];record['phase']='failed'
                self._notify()

    def _isolated_json(self, system, user):
        start=time.monotonic()
        wall_limit = self.deadline
        if not self.idle_timeout_only:
            wall_limit = min(wall_limit, start+self.timeout) if wall_limit is not None else start+self.timeout
        remaining = min(self.timeout, wall_limit-start) if wall_limit is not None else self.timeout
        if self.cancel_event and self.cancel_event.is_set():
            raise LLMError('CANCELLED','Değerlendirme durduruldu.')
        if remaining<=0:
            raise LLMError('TIME_BUDGET','Toplam değerlendirme süresi doldu; kalan bölümler saklandı.')
        previous=list(self.calls)
        self.calls=previous+[dict(attempt=1,settings=self.settings(),phase='starting_worker',
                                 started_at=datetime.now(timezone.utc).isoformat(),**self._input_metrics(system,user))]
        self._notify()
        latest=None
        def ingest(stderr):
            nonlocal latest
            snapshot=progress_snapshot(stderr)
            if snapshot is not None and snapshot!=latest:
                latest=snapshot
                self.calls=previous+snapshot
                self._notify()
        config=dict(base_url=self.base_url,api_key=self.api_key,model=self.model,
                    timeout=self.timeout if self.idle_timeout_only else remaining,
                    max_tokens=self.max_tokens,json_mode=self.json_mode,extra_headers=self.extra_headers,
                    ca_bundle=self.ca_bundle,verify_ssl=self.verify_ssl,include_reasoning=self.include_reasoning,
                    chat_completions_path=self.chat_completions_path,chat_completions_url=self.chat_completions_url,max_retries=self.max_retries,
                    response_kind=self.response_kind,stream_chat=self.stream_chat,
                    stream_include_usage=self.stream_include_usage, stream_json=self.stream_json,
                    temperature=self.temperature, extraction_stage=self.extraction_stage, **self.thinking_options)
        payload=json.dumps(dict(settings=config,system=system,user=user),ensure_ascii=True)
        env=os.environ.copy()
        # Use the base executable directly so terminating a Windows venv redirector cannot leave its child running.
        root=Path(__file__).resolve().parents[1]
        env['PYTHONPATH']=os.pathsep.join([str(root),sysconfig.get_path('purelib'),sysconfig.get_path('platlib')])
        process=None
        output=errors=''
        complete=False
        try:
            process=subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-s','-m','app.llm_worker'],
                                     stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                                     encoding='utf-8',cwd=root,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            first=True
            while True:
                if self.cancel_event and self.cancel_event.is_set():
                    raise LLMError('CANCELLED','Değerlendirme durduruldu. Tamamlanan bölüm sonuçları korundu.')
                until_deadline = wall_limit-time.monotonic() if wall_limit is not None else None
                if until_deadline is not None and until_deadline <= 0:
                    code='TIME_BUDGET' if self.deadline is not None else 'TIMEOUT'
                    raise LLMError(code,'Değerlendirme süre sınırına ulaştı; kalan bölümler saklandı.')
                try:
                    poll_interval = .25 if until_deadline is None else min(.25, max(.01, until_deadline))
                    output,errors=process.communicate(payload if first else None,timeout=poll_interval)
                    break
                except subprocess.TimeoutExpired as exc:
                    first=False
                    ingest(exc.stderr)
            ingest(errors)
            if process.returncode!=0 or not output.strip():
                code='TLS_RUNTIME' if 'OPENSSL_' in errors else 'WORKER_EXIT'
                raise LLMError(code,'Model bağlantısını yürüten işlem durdu. Uygulama ve kayıtlar korunuyor; Python bağlantı ortamını kontrol edin.')
            try: result=json.loads(output)
            except ValueError as exc: raise LLMError('WORKER_EXIT','Model bağlantı işlemi geçerli sonuç döndürmedi.') from exc
            self.calls=previous+result.get('calls',[])
            complete=True
            if result.get('error_code'):
                raise LLMError(result['error_code'],result.get('message','Model isteği tamamlanamadı.'))
            return result['result']
        except LLMError as exc:
            if process and not complete:
                if process.poll() is None: process.kill()
                output,errors=process.communicate()
                ingest(errors)
            if len(self.calls)>len(previous):
                last=self.calls[-1]
                if last.get('error_code')!=exc.code:
                    try:
                        elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(last['started_at'])).total_seconds()
                    except (KeyError,ValueError,TypeError):
                        elapsed=time.monotonic()-start
                    last.update(error_code=exc.code,failure_stage=last.get('phase'),phase='failed',
                                seconds=round(max(0,elapsed),3))
            self._notify()
            raise
        finally:
            if process and process.poll() is None:
                process.kill()
                output,errors=process.communicate()
                if not complete: ingest(errors)
            if process:
                for pipe in (process.stdin,process.stdout,process.stderr):
                    if pipe: pipe.close()

    def test_connection(self):
        # Tests actual JSON output, not merely HTTP 200; shares model settings.
        result=self.extract_json('Return a JSON object only.', 'Return exactly {"ok": true}.')
        if result.get('ok') is not True: raise LLMError('PROBE_CONTENT','Endpoint responded, but the JSON probe did not match.')
        return {'ok':True,'model':self.model,'seconds':self.calls[-1]['seconds']}

    def probe_routes(self):
        return {'chat_completions':self.test_connection()}

    @staticmethod
    def _extract_content(data, *, allow_tool_calls=True):
        choices=data.get('choices') or []
        msg=(choices[0].get('message') or {}) if choices else {}
        content=msg.get('content')
        if isinstance(content,list): content=''.join(str(x.get('text','')) for x in content if isinstance(x,dict))
        if content and str(content).strip(): return str(content).strip()
        if allow_tool_calls:
            for call in msg.get('tool_calls') or []:
                args=call.get('function',{}).get('arguments')
                if args: return args
        raise LLMError('EMPTY_CONTENT','No final answer. Reasoning-only content is not a result; inspect output budget/provider configuration.')

    @staticmethod
    def _parse_json(content):
        content=content.strip()
        if content.startswith('```'):
            lines=content.splitlines()
            if lines[-1].strip()=='```': content='\n'.join(lines[1:-1]).strip()
        try: parsed=json.loads(content)
        except (ValueError,TypeError) as exc:
            raise LLMError('INVALID_JSON','Final answer is not valid JSON. Raw final output is retained for inspection.') from exc
        if not isinstance(parsed,dict): raise LLMError('INVALID_JSON','Top-level result must be an object.')
        return parsed


def prompt_hash(system,user):
    return hashlib.sha256(json.dumps([system,user],ensure_ascii=False).encode()).hexdigest()

class FixtureClient:
    """Explicit test double; fixture results are NEVER labeled live model scores."""
    def __init__(self,path):
        self.payload=json.loads(Path(path).read_text(encoding='utf-8'));self.index=0;self.calls=[];self.model='OFFLINE_FIXTURE'
    def settings(self): return {'model':self.model,'mode':'fixture'}
    def extract_json(self,system,user):
        key=['architecture','analysis'][self.index];self.index+=1
        result=self.payload[key]
        self.calls.append({'prompt_hash':prompt_hash(system,user),'parsed':result,'seconds':0})
        return result

class ReplayClient:
    def __init__(self,path):
        payload=json.loads(Path(path).read_text(encoding='utf-8'))
        self.records=payload['exchanges'];self.index=0;self.calls=[];self.model='RECORDED_REPLAY'
    def settings(self): return {'model':self.model,'mode':'replay'}
    def extract_json(self,system,user):
        if self.index>=len(self.records): raise LLMError('REPLAY_EXHAUSTED','No recorded response left.')
        record=self.records[self.index];self.index+=1
        if record['prompt_hash']!=prompt_hash(system,user): raise LLMError('REPLAY_MISMATCH','Prompt differs from the recording; use live mode to evaluate a changed prompt.')
        if 'parsed' not in record: raise LLMError(record.get('error_code','REPLAY_FAILURE'),'Recorded call failed.')
        self.calls.append(record)
        return record['parsed']


def from_environment(profile_path=None):
    from .settings import load_settings
    return LLMClient(**load_settings(profile_path))
