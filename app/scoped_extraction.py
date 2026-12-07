"""Extract bounded source groups and reconcile their local architecture identifiers."""
from copy import deepcopy
import json

from .llm_client import LLMError
from .models import ArchitectureModel
from .prompts import EXTRACTION_SYSTEM_PROMPT, extraction_user_prompt
from .scoped_review import batches


def append_unique(target, items):
    for item in items:
        if item not in target:
            target.append(item)


def extract_groups(entries, call, progress, incomplete_groups=None):
    pending = list(batches(entries))
    single_group = len(pending) == 1
    last_error = None
    merged = None
    names, interfaces, used = {}, {}, set()

    def stable_id(preferred):
        candidate = preferred
        suffix = 1
        while candidate in used:
            suffix += 1
            candidate = f'{preferred}_{suffix}'
        used.add(candidate)
        return candidate

    while pending:
        group = pending.pop(0)
        progress(f'{len(group)} kaynaklık grubun mimarisi çıkarılıyor. Bekleyen grup sayısı: {len(pending)}.')
        prompt = extraction_user_prompt(group)
        text = ' '.join(entry.text.casefold() for entry in group)
        known = {(node.id, node.name) for node in names.values() if node.name.casefold() in text}
        if known:
            prompt += '\nPreviously extracted matching components (reuse IDs for the same entity):\n' + json.dumps(sorted(known), ensure_ascii=False)
        try:
            part = ArchitectureModel.model_validate(call(EXTRACTION_SYSTEM_PROMPT, prompt))
        except LLMError as error:
            if error.code not in ('REASONING_EXHAUSTED', 'TRUNCATED'):
                raise
            if len(group) < 2:
                if incomplete_groups is None:
                    raise
                incomplete_groups.append(dict(source_ids=[group[0].requirement_id], error_code=error.code))
                last_error = error
                continue
            single_group = False
            middle = (len(group) + 1) // 2
            pending[:0] = [group[:middle], group[middle:]]
            continue
        if single_group:
            return part
        if merged is None:
            merged = ArchitectureModel(system_name=part.system_name, purpose=part.purpose, components=[], connections=[])
        node_ids, edge_ids = {}, {}
        for node in part.components:
            key = (node.id, ' '.join(node.name.casefold().split()), node.category)
            if node.id in node_ids:
                raise LLMError('SCHEMA', 'Bölümde aynı bileşen kimliği iki kez kullanıldı.')
            existing = names.get(key)
            if existing is None:
                existing = node.model_copy(deep=True, update={'id':stable_id(node.id)})
                names[key] = existing
                names[(existing.id, key[1], key[2])] = existing
                merged.components.append(existing)
            else:
                append_unique(existing.evidence, node.evidence)
                existing.description = existing.description or node.description
            node_ids[node.id] = existing.id
        for edge in part.connections:
            if edge.source not in node_ids or edge.target not in node_ids or edge.id in edge_ids:
                raise LLMError('SCHEMA', 'Bölümdeki bağlantının kimliği veya uçları geçersiz.')
            source, target = node_ids[edge.source], node_ids[edge.target]
            key = (source, target, edge.direction, edge.type, edge.protocol, edge.label, edge.description)
            existing = interfaces.get(key)
            if existing is None:
                existing = edge.model_copy(deep=True, update={'id':stable_id(edge.id),'source':source,'target':target})
                interfaces[key] = existing
                merged.connections.append(existing)
            else:
                append_unique(existing.evidence, edge.evidence)
            edge_ids[edge.id] = existing.id
        for coverage in part.requirement_coverage:
            record = deepcopy(coverage)
            for field, mapping in (('related_component_ids', node_ids), ('contextual_component_ids', node_ids),
                                   ('related_connection_ids', edge_ids), ('contextual_connection_ids', edge_ids)):
                try:
                    setattr(record, field, [mapping[k] for k in getattr(record, field)])
                except KeyError as exc:
                    raise LLMError('SCHEMA', 'Kapsama kaydı bilinmeyen bir öğeye bağlı.') from exc
            append_unique(merged.requirement_coverage, [record])
        append_unique(merged.assumptions, part.assumptions)
    if merged is None and last_error is not None:
        raise last_error
    return merged
