"""Decode chat replies without relaxing the architecture/analysis JSON contract."""
import json
import re


class AssistantFormatError(ValueError):
    def __init__(self, message, code='INVALID_JSON'):
        super().__init__(message)
        self.code = code


JSON_START = re.compile(r'\{|\[(?=\s*(?:[\[{"\]]|true\b|false\b|null\b|-?\d))')
ANSWER_FIELD = re.compile(r'\{\s*"answer"\s*:\s*')


def visible_text(content):
    """Remove private reasoning and require a visible final answer."""
    text = content.strip().lstrip('\ufeff').strip()
    # Some reasoning models put a complete thinking block before their final answer.
    # An unfinished block must never become a visible answer or a proposed edit.
    while text.startswith('<think>'):
        end = text.find('</think>')
        if end < 0:
            raise AssistantFormatError('No final assistant answer.', 'EMPTY_CONTENT')
        text = text[end + len('</think>'):].strip()
    if not text:
        raise AssistantFormatError('No final assistant answer.', 'EMPTY_CONTENT')
    if '<think>' in text or '</think>' in text:
        raise AssistantFormatError('Unexpected reasoning block in final answer.')

    return text


def chat_answer(content):
    """Keep prose as written. If a provider wraps it, read only the answer field."""
    text = visible_text(content)
    candidate = text
    fenced = re.fullmatch(r'```(?:json)?[ \t]*\r?\n(.*?)```', text, re.S | re.I)
    if fenced:
        candidate = fenced[1].strip()
    if candidate.startswith('{'):
        # Some providers still wrap prose in JSON. Recover only a complete
        # answer string; a partial or malformed change list has no effect.
        field = ANSWER_FIELD.match(candidate)
        if field:
            try:
                value, _ = json.JSONDecoder().raw_decode(candidate, field.end())
            except ValueError:
                pass
            else:
                if isinstance(value, str):
                    return visible_text(value)
        try:
            decoded = json.loads(candidate)
        except ValueError:
            decoded = None
        if isinstance(decoded, dict) and isinstance(decoded.get('answer'), str):
            return visible_text(decoded['answer'])
        if field or re.match(r'\{\s*"(?:commands|citations|findings)"\s*:', candidate):
            raise AssistantFormatError('No readable chat answer in the provider envelope.', 'EMPTY_CONTENT')
    return text


def recover_proposal_answer(content):
    """Read a complete opening answer from one broken proposal envelope."""
    text = visible_text(content)
    fenced = re.fullmatch(r'```(?:json)?[ \t]*\r?\n(.*?)```', text, re.S | re.I)
    if fenced:
        text = fenced[1].strip()
    field = ANSWER_FIELD.match(text)
    if not field:
        return None
    decoder = json.JSONDecoder()
    try:
        decoder.raw_decode(text)
    except ValueError:
        # The leading object itself is broken. A valid object followed by a
        # second candidate remains ambiguous and cannot use this fallback.
        try:
            answer, end = decoder.raw_decode(text, field.end())
        except ValueError:
            return None
    else:
        return None
    if not isinstance(answer, str) or not answer.strip():
        return None
    tail = text[end:].lstrip()
    if tail and not re.match(r',\s*"(?:citations|commands)"\s*:', tail):
        return None
    return visible_text(answer)


def parse_assistant_content(content):
    """Accept prose or one complete proposal object."""
    text = visible_text(content)

    try:
        value = json.loads(text)
    except ValueError:
        value = None
    else:
        if not isinstance(value, dict):
            raise AssistantFormatError('Assistant JSON must be an object.')
        return value, 'json'

    if text.startswith('"'):
        raise AssistantFormatError('Invalid assistant JSON string.')

    # A fenced object may be surrounded by a short explanation. Strip only its
    # envelope; JSON strings and the commands within it are parsed unchanged.
    fences = list(re.finditer(r'```(?:json)?[ \t]*\r?\n(.*?)```', text, re.S | re.I))
    if fences:
        if len(fences) != 1 or text.count('```') != 2:
            raise AssistantFormatError('Ambiguous assistant code blocks.')
        match = fences[0]
        try:
            value = json.loads(match[1].strip())
        except ValueError as exc:
            raise AssistantFormatError('Invalid fenced assistant JSON.') from exc
        outside = text[:match.start()] + text[match.end():]
        if not isinstance(value, dict) or JSON_START.search(outside):
            raise AssistantFormatError('Ambiguous assistant JSON.')
        return value, 'wrapped_json'
    if '```json' in text.lower():
        raise AssistantFormatError('Unfinished assistant JSON block.')

    # Also accept one complete object with prose before/after it. Do not scan
    # past an invalid candidate or accept several competing change packages.
    decoder = json.JSONDecoder()
    candidates = []
    offset = 0
    while match := JSON_START.search(text, offset):
        start = match.start()
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError as exc:
            raise AssistantFormatError('Invalid embedded assistant JSON.') from exc
        candidates.append(value)
        offset = end
    if candidates:
        if len(candidates) != 1 or not isinstance(candidates[0], dict):
            raise AssistantFormatError('Ambiguous assistant JSON.')
        return candidates[0], 'wrapped_json'

    # Free text has no executable interpretation. Structured edits always pass
    # the assistant schema, source checks and a separate engineer preview.
    return {'answer': text, 'citations': [], 'commands': []}, 'text'
