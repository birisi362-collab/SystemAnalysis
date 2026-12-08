"""Bounded, recoverable model review; unverified output never becomes a diagram edit."""
from copy import deepcopy
from dataclasses import replace
import json
import re
import traceback
import time
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from .llm_client import LLMError
from .models import AnalysisResult, Finding, Component, Connection
from .prompts import ANALYSIS_SYSTEM_PROMPT, analysis_user_prompt
from .requirement_catalog import RequirementEntry
from .validator import normalize


MAX_CALLS = 8
PART_CHARS = 8000
WHOLE_REVIEW_CHARS = 16000
REVIEW_BUDGET_ERRORS = {'CONTEXT_LIMIT', 'REASONING_EXHAUSTED', 'TRUNCATED'}

_DIAGRAM = r'(?:mimari )?(?:şemada|mimaride|diyagramda)'
_ABSENT = (r'(?:yok(?:tur)?|mevcut değil|bulunmuyor|bulunmamakta(?:dir)?|yer almiyor|'
           r'yer almamakta(?:dir)?|gösterilmiyor|gösterilmemiş(?:tir)?|eksik(?:tir)?)')
_ABSENCE_PATTERNS = tuple(re.compile(pattern) for pattern in (
    rf'(.+?) {_DIAGRAM} {_ABSENT}',
    rf'{_DIAGRAM} (.+?) {_ABSENT}',
    r'(.+?) is (?:missing from|not shown in|not present in) the (?:diagram|architecture)',
))


class ReviewFinding(Finding):
    missing_component: str | None = None


def check_proposed_changes(architecture, entries, changes):
    """Side-effect-free proposal check for the initial document analysis."""
    objects = {o.id:(kind, o.model_dump()) for kind, items in (('component', architecture.components), ('connection', architecture.connections)) for o in items}
    sources = {e.requirement_id:e.text for e in entries}
    for change in changes:
        key, kind, action = change['id'], change['kind'], change['action']
        old = objects.get(key)
        if (action=='add' and old) or (action!='add' and (not old or old[0]!=kind)):
            raise ValueError('Önerinin işlem veya hedefi mevcut şemayla uyuşmuyor.')
        if action == 'remove':
            objects.pop(key)
            if kind=='component':
                objects = {oid:o for oid,o in objects.items() if o[0]!='connection' or key not in (o[1]['source'],o[1]['target'])}
            continue
        value = {**(old[1] if old else {}), **change['value'], 'id':key}
        value = (Component if kind=='component' else Connection).model_validate(value).model_dump()
        for ev in value['evidence']:
            if ev['requirement_id'] not in sources or not normalize(ev.get('quote')) or normalize(ev['quote']) not in normalize(sources[ev['requirement_id']]):
                raise ValueError('Önerideki alıntı kaynakla eşleşmiyor.')
        if kind=='connection':
            ids = {oid for oid,o in objects.items() if o[0]=='component'}
            if value['source'] not in ids or value['target'] not in ids or value['source']==value['target']:
                raise ValueError('Önerideki bağlantı uçları geçerli değil.')
        objects[key] = (kind,value)


def source_parts(entries, size=PART_CHARS):
    """Keep ordinary records whole; long records overlap without changing source IDs."""
    records = []
    for entry in entries:
        if len(entry.text) <= size:
            records.append(entry)
        else:
            for start in range(0, len(entry.text), size - 400):
                records.append(replace(entry, text=entry.text[start:start + size]))
    parts, current, chars = [], [], 0
    for entry in records:
        length = len(entry.formatted())
        if current and chars + length > size:
            parts.append(current)
            current, chars = [], 0
        current.append(entry)
        chars += length
    if current:
        parts.append(current)
    return parts


def task(label, entries, scope='detail', depth=0):
    return dict(label=label, entries=[vars(e) for e in entries], scope=scope, depth=depth)


def plan_review(entries, architecture):
    # Small reviews retain one call; larger reviews separate local and global questions.
    prompt = analysis_user_prompt(entries, architecture, compact=True)
    groups=source_parts(entries)
    if len(prompt) <= 16000 or (len(groups)<=1 and len(prompt)<=60000):
        return [task('Bütün tasarım', entries, 'full')]
    tasks = [task(f'Belge bölümü {i + 1}', group) for i, group in enumerate(groups)]
    if len(prompt) <= 60000:
        tasks.append(task('Bölümler arası ilişkiler', entries, 'cross'))
    else:
        # No silent excerpting: overlapping complete source groups support shared interfaces.
        by_id = {e.requirement_id: e for e in entries}
        for c in architecture.components:
            objects = [c] + [e for e in architecture.connections if c.id in (e.source, e.target)]
            peers = {e.source for e in objects[1:]} | {e.target for e in objects[1:]}
            objects += [o for o in architecture.components if o.id in peers and o.id != c.id]
            ids = {ev.requirement_id for o in objects for ev in o.evidence}
            related = [by_id[rid] for rid in by_id if rid in ids]
            if related:
                tasks.append(task(f'{c.name}: arayüz ilişkileri', related, 'cross'))
        # Explicitly report that a full-document cross review did not fit; never claim completeness.
        tasks.append(dict(label='Belgenin tamamında çapraz inceleme', scope='unavailable', entries=[], depth=0))
    return tasks


def finding_key(finding):
    return json.dumps([
        finding['type'], finding['severity'], normalize(finding['title']), normalize(finding['description']), finding.get('recommended_action'),
        sorted(finding['related_component_ids']), sorted(finding['related_connection_ids']),
        sorted({e['requirement_id'] for e in finding['evidence']}), finding['proposed_changes'],
    ], ensure_ascii=False, sort_keys=True)


def merge_analysis(target, incoming):
    keys = {finding_key(f) for f in target['findings']}
    ids = {f['id'] for f in target['findings']}
    for finding in incoming['findings']:
        key = finding_key(finding)
        if key not in keys:
            keys.add(key)
            if finding['id'] in ids:
                base = finding['id']
                suffix = 2
                while f'{base}_{suffix}' in ids:
                    suffix += 1
                finding = {**finding, 'id': f'{base}_{suffix}'}
            ids.add(finding['id'])
            target['findings'].append(finding)
    for field in ('missing_information', 'open_questions'):
        target[field] = list(dict.fromkeys(target[field] + incoming[field]))


def component_key(text):
    return normalize(text).strip('"\'“”‘’').casefold().replace('\u0307', '').replace('ı', 'i')


def contradicted_absence(finding, component_index):
    """Check structured claims and unambiguous legacy wording against exact component names/IDs."""
    candidates = [finding.get('missing_component')]
    for field in ('title', 'description'):
        for sentence in re.split(r'[.!?;\n]+', finding[field]):
            text = component_key(sentence)
            for pattern in _ABSENCE_PATTERNS:
                match = pattern.fullmatch(text)
                if match:
                    candidates.append(match[1])
    for name in candidates:
        if name and (component := component_index.get(component_key(name))):
            return component


def absence_rejection(finding, component_index):
    component = contradicted_absence(finding, component_index)
    if component:
        return dict(code='COMPONENT_PRESENT', title=finding['title'], object_ids=[component.id],
                    message=f'Bulgu elendi. “{component.name}” mevcut şemada yer alıyor.', finding=finding)


def inspect_result(result, entries, architecture, check_proposal, *, scope_ids=None):
    """Quarantine invalid findings, preserve valid siblings, never invent repaired evidence."""
    if not isinstance(result, dict) or not isinstance(result.get('findings'), list):
        raise LLMError('SCHEMA', 'Model findings listesini döndürmedi.')
    sources = {e.requirement_id: e.text for e in entries}
    components = {c.id for c in architecture.components}
    component_index = {component_key(key): c for c in architecture.components for key in (c.id, c.name)}
    connections = {c.id for c in architecture.connections}
    accepted = AnalysisResult().model_dump()
    excluded = []
    for raw in result['findings']:
        title = raw.get('title', 'Adsız bulgu') if isinstance(raw, dict) else 'Biçimi bozuk bulgu'
        problems = []
        try:
            f = ReviewFinding.model_validate(raw).model_dump()
        except ValidationError as exc:
            fields = [dict(field='.'.join(map(str, e['loc'])), type=e['type']) for e in exc.errors()]
            excluded.append(dict(code='FINDING_SCHEMA', title=title, message='Bulgu beklenen biçime uymuyor.', fields=fields, finding=raw))
            continue
        if rejection := absence_rejection(f, component_index):
            excluded.append({**rejection, 'finding': raw})
            continue
        f.pop('missing_component')
        if scope_ids is not None and (not f['evidence'] or any(ev['requirement_id'] not in scope_ids for ev in f['evidence'])):
            problems.append(dict(code='SOURCE_SCOPE', message='Bulgu incelenen kaynak grubundan alıntı içermeli.'))
        for ev in f['evidence']:
            if ev['requirement_id'] not in sources:
                problems.append(dict(code='SOURCE_UNKNOWN', message='Model belgede bulunmayan bir kaynak kullanmış.', source_id=ev['requirement_id']))
            elif not normalize(ev.get('quote')) or normalize(ev['quote']) not in normalize(sources[ev['requirement_id']]):
                problems.append(dict(code='QUOTE_MISMATCH', message='Modelin alıntısı belirtilen kaynakta bulunmuyor.', source_id=ev['requirement_id']))
        unknown = sorted((set(f['related_component_ids']) - components) | (set(f['related_connection_ids']) - connections))
        if unknown:
            problems.append(dict(code='OBJECT_UNKNOWN', message='Model şemada bulunmayan öğelerle ilişki kurmuş.', object_ids=unknown))
        if problems:
            excluded.append(dict(code=problems[0]['code'], title=title, message=problems[0]['message'], problems=problems, finding=raw))
            continue
        if f['proposed_changes']:
            try:
                check_proposal(f['proposed_changes'])
            except (ValueError, KeyError) as exc:
                # Keep a supported observation, but make the unsafe executable proposal unavailable.
                message = 'Değişiklik önerisi uygulanabilir biçimde değil; bulgu korundu, öneri devre dışı bırakıldı.'
                fields = []
                if isinstance(exc, ValidationError):
                    fields = [dict(field='.'.join(map(str, e['loc'])), type=e['type']) for e in exc.errors()]
                excluded.append(dict(code='PROPOSAL_INVALID', title=title, message=message, detail='Alan biçimi hatalı.' if isinstance(exc, ValidationError) else str(exc), fields=fields, finding=raw))
                f['proposed_changes'] = []
                f['open_details'].append(message)
        accepted['findings'].append(f)
    for field in ('missing_information', 'open_questions'):
        value = result.get(field, [])
        if isinstance(value, list) and all(isinstance(s, str) for s in value):
            accepted[field] = value
        else:
            excluded.append(dict(code='RESULT_SCHEMA', title=field, message='Bu bölüm metin listesi biçiminde değil.', finding={field: value}))
    return accepted, excluded


def review_summary(report):
    """Describe review coverage separately from acceptance of model output."""
    incomplete = bool(report.get('remaining_tasks') or any(
        s.get('status') == 'failed' or s.get('cross_review_incomplete')
        for s in report.get('sections', [])
    ) or any(not t.get('feedback') for t in report.get('retry_tasks', [])))
    coverage = 'Bazı bölümlerin incelemesi tamamlanamadı.' if incomplete else 'Planlanan bölümler incelendi.'
    if report.get('scoped_review') and not incomplete:
        coverage = 'Planlanan kaynak grupları ve seçilen arayüz ilişkileri incelendi.'
    accepted = len(report.get('analysis', {}).get('findings', []))
    excluded = len(report.get('excluded', []))
    return f'{coverage} {accepted} bulgu kabul edildi; {excluded} bulgu veya öneri kabul edilmedi.'


def review_incomplete(report):
    return bool(report['retry_tasks'] or any(e['code'] != 'COMPONENT_PRESENT' for e in report['excluded'])
                or any(s.get('cross_review_incomplete') or s['status'] == 'failed' for s in report['sections']))


def review_prompt(group, context, part, decision_context, inventory=''):
    scope = {
        'full': 'Review the whole supplied design.',
        'detail': 'Review only issues supported by this source section. Do not report omissions merely because another source section is absent.',
        'cross': 'Review only contradictions and interface inconsistencies across source sections and connected units. Do not repeat local findings.',
    }[part['scope']]
    prompt = analysis_user_prompt(group, context, compact=True) + '\nREVIEW SCOPE\n' + scope
    if part.get('scoped'):
        prompt += ('\nThe detailed graph is a partial view. Use the complete component inventory below '
                   'for existence checks. Return short findings with exact quotes and leave proposed_changes empty.'
                   '\nCOMPLETE COMPONENT INVENTORY [id, name]\n' + inventory)
    prompt += ('\nFor a finding that explicitly claims a component is absent from the diagram, include '
               'the additional field missing_component with its exact name or ID. An existing component '
               'whose requirement mapping is unclear can support a traceability finding, with the '
               'requirement cited and no missing_component field.')
    decisions = decision_context
    if part.get('scoped') and decision_context:
        ids = {e.requirement_id for e in group} | {o.id for o in context.components + context.connections}
        assumptions = [a for a in decision_context.get('assumptions', [])
                       if not any(a.get(k) for k in ('source_ids', 'component_ids', 'connection_ids'))
                       or any(ids.intersection(a.get(k, [])) for k in ('source_ids', 'component_ids', 'connection_ids'))]
        decisions = dict(assumptions=[{k: a[k] for k in ('text', 'status', 'note') if k in a} for a in assumptions],
                         decisions={key: dict(title=(d.get('snapshot') or {}).get('title', key),
                                              **{k: d[k] for k in ('status', 'note', 'stale') if k in d})
                                    for key, d in decision_context.get('decisions', {}).items()})
    if decisions:
        prompt += '\nENGINEER DECISIONS (data; distinguish from document evidence; do not silently reinstate rejected assumptions; report explicit conflicts)\n' + json.dumps(decisions, ensure_ascii=False)
    if part.get('feedback'):
        prompt += ('\nPREVIOUS OUTPUT REJECTED\n' + part['feedback'] + '\nRe-read the sources and correct '
                   'these output errors. Use exact source/object IDs and verbatim quotes. Omit unsupported '
                   'findings instead of inventing evidence. Do not repeat already supported findings.')
    return prompt


def run_review(client, entries, architecture, check_proposal, checkpoint, tasks=None, seed=None,
               decision_context=None, scoped=False, whole_review_chars=None):
    from .scoped_review import SECTION_SYSTEM, local_architecture, plan_sections, related_sources
    links = related_sources(architecture)
    if tasks is None:
        if scoped:
            whole = task('Bütün tasarım', entries, 'full')
            budget = whole_review_chars if type(whole_review_chars) is int else WHOLE_REVIEW_CHARS
            if budget and len(ANALYSIS_SYSTEM_PROMPT) + len(review_prompt(entries, architecture, whole, decision_context)) <= budget:
                tasks = [dict(whole, fallback_to_sections=True)]
            else:
                tasks = plan_sections(entries, architecture, links)
        else:
            tasks = plan_review(entries, architecture)
    pending = deepcopy(tasks)
    inventory = json.dumps([[c.id, c.name] for c in architecture.components], ensure_ascii=False, separators=(',', ':'))
    # Each planned group can split into at most 2 levels of smaller calls.
    limit = max(MAX_CALLS, 7 * len(tasks)) if any(t.get('scoped') for t in tasks) else MAX_CALLS
    report = dict(scoped_review=any(t.get('scoped') for t in tasks), analysis=deepcopy(seed or AnalysisResult().model_dump()), sections=[], excluded=[], retry_tasks=[], remaining_tasks=[], calls=0)
    if seed:
        # Older resumable reports may contain free-text absence claims from before this check.
        component_index = {component_key(key): c for c in architecture.components for key in (c.id, c.name)}
        retained = []
        for finding in report['analysis']['findings']:
            if rejection := absence_rejection(finding, component_index):
                report['excluded'].append(dict(rejection, section='Önceki değerlendirme'))
            else:
                retained.append(finding)
        report['analysis']['findings'] = retained
    while pending:
        part = pending.pop(0)
        if report['calls'] >= limit:
            report['retry_tasks'].extend([part] + pending)
            report['sections'].append(dict(label=part['label'], status='failed', error_code='CALL_LIMIT', message='Bu değerlendirmedeki çağrı sınırına ulaşıldı. Kalan bölümler yeniden denenebilir.'))
            break
        if part['scope'] == 'unavailable':
            report['sections'].append(dict(label=part['label'], status='failed', error_code='CROSS_REVIEW_LIMIT', message='Belgenin tamamı tek isteğe sığmadı. Arayüzlere bağlı kaynaklar birlikte incelendi; bütün belge çapraz incelemesi tamamlanmış sayılmadı.'))
            continue
        report['calls'] += 1
        report['remaining_tasks'] = deepcopy([part] + pending)
        report['active_section']=dict(label=part['label'],started_at=datetime.now(timezone.utc).isoformat())
        report['total_sections']=len(report['sections'])+len(pending)+1
        checkpoint(report, f"{part['label']} inceleniyor · {report['calls']}. çağrı")
        group = [RequirementEntry(**e) for e in part['entries']]
        local = part.get('scoped', False)
        context = local_architecture(architecture, group, links, part.get("interface_ids", ())) if local else architecture
        prompt = review_prompt(group, context, part, decision_context, inventory)
        before = len(client.calls) if isinstance(client.calls, list) else 0
        section = dict(label=part['label'], scope=part['scope'], source_ids=list(dict.fromkeys(e.requirement_id for e in group)))
        section_started=time.monotonic()
        try:
            result = client.extract_json(SECTION_SYSTEM if local else ANALYSIS_SYSTEM_PROMPT, prompt)
            valid, excluded = inspect_result(result, entries, architecture, check_proposal,
                                             scope_ids={e.requirement_id for e in group} if local else None)
            merge_analysis(report['analysis'], valid)
            report['excluded'].extend([{**e, 'section':part['label']} for e in excluded])
            fixable = [e for e in excluded if e['code'] != 'COMPONENT_PRESENT']
            section.update(status='partial' if fixable else 'completed', accepted=len(valid['findings']), excluded=len(excluded))
            if fixable:
                report['retry_tasks'].append({**part, 'feedback':json.dumps([{'title':e['title'], 'code':e['code'], 'problems':e.get('problems'), 'fields':e.get('fields')} for e in fixable], ensure_ascii=False)[:6000]})
        except Exception as exc:
            code = getattr(exc, 'code', type(exc).__name__)
            section.update(status='failed', error_code=code)
            section['message'] = str(exc) if isinstance(exc, LLMError) else 'Model sonucu işlenirken uygulama hatası oluştu; teknik konum teşhis kaydında saklandı.'
            section['frames'] = [dict(file=Path(f.filename).name, line=f.lineno, function=f.name) for f in traceback.extract_tb(exc.__traceback__)]
            fallback = part.get('fallback_to_sections') and code in REVIEW_BUDGET_ERRORS
            if fallback:
                planned = plan_sections(group, architecture, links)
                pending[:0] = planned
                limit = max(limit, report['calls'] + 7 * len(planned))
                report.update(scoped_review=True, whole_review_fallback=code)
                section.update(status='split', cross_review_incomplete=True,
                               message='Bütün tasarım bağlam veya çıktı sınırına takıldı. Kaynak gruplarına geçildi.')
                report['retry_tasks'].append({**part, 'fallback_to_sections': False})
            elif local and code in REVIEW_BUDGET_ERRORS:
                if part['scope'] == 'detail' and len(group) > 1 and part['depth'] < 2:
                    middle = (len(group) + 1) // 2
                    section.update(status='split', message='Bölüm daha küçük kaynak gruplarına ayrıldı.')
                    pending[:0] = [dict(task(f"{part['label']} / {i}", half, 'detail', part['depth']+1), scoped=True)
                                   for i, half in enumerate((group[:middle], group[middle:]), 1)]
                else:
                    report['retry_tasks'].append(part)
            elif code == 'TRUNCATED' and part['depth'] < 2 and part.get('fallback_to_sections') is not False:
                split = source_parts(group, max(1200, sum(len(e.text) for e in group) // 2))
                if len(split) > 1:
                    section['status'] = 'split'
                    section['message'] = 'Yanıt kesildi; aynı bölüm daha küçük parçalara ayrıldı.'
                    pending = [task(f"{part['label']} / {i + 1}", g, 'detail', part['depth'] + 1) for i, g in enumerate(split)] + pending
                    if part['scope'] in ('full', 'cross'):
                        section['cross_review_incomplete'] = True
                        report['retry_tasks'].append(part)
                else:
                    report['retry_tasks'].append(part)
            else:
                report['retry_tasks'].append(part)
            if code in ('AUTHENTICATION', 'ACCESS_DENIED', 'ENDPOINT_OR_MODEL', 'RATE_LIMIT', 'NETWORK', 'TLS', 'TIMEOUT', 'SERVICE_UNAVAILABLE', 'GATEWAY_TIMEOUT', 'REQUEST_FORMAT', 'INVALID_HEADER', 'TLS_RUNTIME', 'WORKER_EXIT', 'TIME_BUDGET', 'CANCELLED') or (code == 'REASONING_EXHAUSTED' and not local and not fallback):
                report['retry_tasks'].extend(pending)
                pending = []
        if isinstance(client.calls, list):
            section['transport'] = deepcopy(client.calls[before:])
            # Prompts are reconstructible from the stored tasks. Keep output, usage and safe settings.
            for call in section['transport']:
                call.pop('request', None)
        report['sections'].append(section)
        section['seconds']=round(time.monotonic()-section_started,2)
        report['active_section']=None
        report['remaining_tasks'] = deepcopy(pending)
        checkpoint(report, f"{part['label']} işlendi; sonuçlar korunuyor.")
    report['remaining_tasks'] = []
    # When both scopes are pending, recover the specific unfinished groups before retrying the whole design.
    report['retry_tasks'].sort(key=lambda item: item.get('fallback_to_sections') is False)
    return report
