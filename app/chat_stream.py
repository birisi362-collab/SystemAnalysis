"""Collect a Chat Completions event stream without retaining reasoning text."""
import json
import time

import requests
from urllib3.exceptions import DecodeError, ProtocolError, ReadTimeoutError

from .transport_diagnostics import redact_text, safe_usage


def lines(response):
    read = getattr(response.raw, 'read1', None)
    if read is None:
        yield from response.iter_lines(chunk_size=1)
        return
    pending = b''
    # read1 returns available bytes without waiting to fill the buffer.
    try:
        while chunk := read(8192, decode_content=True):
            *complete, pending = (pending + chunk).split(b'\n')
            for line in complete:
                yield line.rstrip(b'\r')
    except ReadTimeoutError as exc:
        raise requests.exceptions.ReadTimeout(str(exc)) from exc
    except ProtocolError as exc:
        raise requests.exceptions.ChunkedEncodingError(str(exc)) from exc
    except DecodeError as exc:
        raise requests.exceptions.ContentDecodingError(str(exc)) from exc


def events(response):
    data = []
    for line in lines(response):
        if not line:
            if data:
                yield b'\n'.join(data)
                data.clear()
        elif line.startswith(b'data:'):
            data.append(line[5:].lstrip(b' '))


def collect_chat(response, record, start, notify, secrets):
    parts = []
    pending = ''
    in_reasoning = False
    for event in events(response):
        if event.strip() == b'[DONE]':
            break
        chunk = json.loads(event)
        if not isinstance(chunk, dict):
            raise ValueError('Invalid chat completion event.')
        before = record.copy()
        elapsed = round(time.monotonic() - start, 3)
        record.setdefault('first_event_seconds', elapsed)
        if not record.get('request_id') and isinstance(chunk.get('id'), str):
            record['request_id'] = redact_text(chunk['id'], secrets, 200)
        if isinstance(chunk.get('model'), str):
            record['served_model'] = redact_text(chunk['model'], secrets, 200)
        usage = safe_usage(chunk.get('usage'))
        if usage:
            record['usage'] = usage
        if chunk.get('error'):
            return {'error': chunk['error'], 'usage': record.get('usage')}

        for choice in chunk.get('choices') or []:
            if choice.get('index', 0) != 0:
                continue
            delta = choice.get('delta') or {}
            if delta.get('reasoning') or delta.get('reasoning_content'):
                record.setdefault('first_reasoning_seconds', elapsed)
            content = delta.get('content')
            if isinstance(content, str) and content:
                parts.append(content)
                if 'first_content_seconds' not in record:
                    # A backend without a reasoning parser may emit inline tags.
                    pending = (pending + content).lstrip('\ufeff \t\r\n')
                    if pending.startswith('<think>'):
                        record.setdefault('first_reasoning_seconds', elapsed)
                        in_reasoning = True
                    if in_reasoning:
                        _, end, after = pending.partition('</think>')
                        pending = after.lstrip() if end else pending[-7:]
                        in_reasoning = not end
                    if not in_reasoning and pending and not '<think>'.startswith(pending):
                        record['first_content_seconds'] = elapsed
            if isinstance(choice.get('finish_reason'), str):
                record['finish_reason'] = redact_text(choice['finish_reason'], secrets, 100)
        if record != before:
            notify()

    if not record.get('finish_reason'):
        return None
    return {'choices': [{'message': {'content': ''.join(parts)}, 'finish_reason': record['finish_reason']}],
            'usage': record.get('usage')}
