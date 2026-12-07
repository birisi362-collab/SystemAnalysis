"""Content-free call telemetry shared by the worker, job store and UI."""
from copy import deepcopy
import json
import math
import re


PROGRESS_PREFIX = 'WORKBENCH_TELEMETRY '
TOKEN_FIELDS = ('prompt_tokens', 'completion_tokens', 'total_tokens')
CALL_FIELDS = ('attempt', 'settings', 'started_at', 'phase', 'failure_stage', 'seconds',
               'http_status', 'header_seconds', 'http_seconds', 'request_id', 'provider_code', 'provider_type',
               'provider_message', 'error_code', 'finish_reason', 'served_model', 'provider',
               'input_chars', 'system_chars', 'user_chars', 'input_utf8_bytes', 'usage',
               'first_event_seconds', 'first_reasoning_seconds', 'first_content_seconds',
               'exception_type', 'transport_message', 'retry_delay_seconds')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def redact_text(value, secrets=(), limit=4000):
    text = str(value)
    for secret in sorted((s for s in secrets if isinstance(s, str) and s), key=len, reverse=True):
        text = text.replace(secret, '[gizlendi]')
    text = re.sub(r'(?i)bearer\s+[^\s"<>]+|\bsk-[a-z0-9_-]+', '[gizlendi]', text)
    text = re.sub(r'(?i)(https?://)[^\s/@]+:[^\s/@]+@', r'\1[gizlendi]@', text)
    text = re.sub(r'(?i)(["\']?(?:api[_-]?key|authorization|access_token|token)["\']?\s*[:=]\s*["\']?)[^\s,"\'<>]+', r'\1[gizlendi]', text)
    return text[:limit]


def safe_usage(value):
    if not isinstance(value, dict):
        return None
    usage = {k: value[k] for k in TOKEN_FIELDS if number(value.get(k))}
    reasoning = (value.get('completion_tokens_details') or {}).get('reasoning_tokens') if isinstance(value.get('completion_tokens_details'), dict) else None
    if number(reasoning):
        usage['completion_tokens_details'] = {'reasoning_tokens': reasoning}
    return usage or None


def safe_calls(calls):
    if not isinstance(calls, list):
        return []
    result = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        item = {k: deepcopy(call[k]) for k in CALL_FIELDS if k in call}
        settings = item.get('settings')
        if isinstance(settings, dict):
            item['settings'] = {k: settings[k] for k in ('model', 'endpoint', 'timeout', 'json_mode', 'max_tokens', 'max_retries', 'temperature', 'include_reasoning', 'tls_verified', 'stream', 'extraction_stage', 'reasoning_effort') if k in settings}
        item['usage'] = safe_usage(item.get('usage'))
        result.append(item)
    return result


def summarize_calls(calls):
    records = safe_calls(calls)
    totals, coverage = {}, {}
    for key in TOKEN_FIELDS:
        values = [c['usage'][key] for c in records if c.get('usage') and key in c['usage']]
        totals[key] = sum(values) if values else None
        coverage[key] = len(values)
    return dict(transport_calls=records, transport_attempts=len(records), token_usage=totals,
                token_usage_coverage=coverage)


def progress_snapshot(stderr):
    """Use the last complete progress line, including after process termination."""
    if isinstance(stderr, bytes):
        stderr = stderr.decode('utf-8', errors='replace')
    for line in reversed((stderr or '').splitlines()):
        if not line.startswith(PROGRESS_PREFIX):
            continue
        try:
            data = json.loads(line[len(PROGRESS_PREFIX):])
        except ValueError:
            continue
        if isinstance(data, list):
            return safe_calls(data)
    return None
