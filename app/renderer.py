import html
import json
from pathlib import Path

from .presentation_labels import generated_label, object_labels, presentation_formatter, source_labels


def _ids(architecture):
    return {c.id:f'n{i}' for i,c in enumerate(architecture.components)}

def _label(value):
    # Encode grammar-sensitive characters for quoted Mermaid labels.
    replacements={'&':'#38;','"':'#34;','<':'#60;','>':'#62;','|':'#124;','[':'#91;',']':'#93;','{':'#123;','}':'#125;','`':'#96;','\\':'#92;'}
    return ''.join(replacements.get(c,c) for c in value.replace('\n',' '))


def _edge_caption(edge, format_text):
    parts = list(dict.fromkeys(value for value in (edge.label, edge.protocol) if value and not generated_label(value)))
    return format_text(' / '.join(parts) or 'Bağlantı')


def render_mermaid(final):
    a=final.architecture;ids=_ids(a);lines=['flowchart LR']
    labels = object_labels(a.model_dump())
    format_text = presentation_formatter(source_labels(final.source_catalog))
    for c in a.components: lines.append(f'    {ids[c.id]}["{_label(format_text(labels[c.id]))}"]')
    for e in a.connections:
        if e.source not in ids or e.target not in ids: continue
        label = _edge_caption(e, format_text)
        arrow = '<-->' if e.direction == 'bidirectional' else '-->'
        lines.append(f'    {ids[e.source]} {arrow}|"{_label(label)}"| {ids[e.target]}')
    return '\n'.join(lines)

def render_dot(final):
    a=final.architecture;ids=_ids(a);lines=['digraph SystemArchitecture {','rankdir=LR;','node [shape=box,fontname="Arial"];']
    labels = object_labels(a.model_dump())
    format_text = presentation_formatter(source_labels(final.source_catalog))
    for c in a.components: lines.append(f'{ids[c.id]} [label={json.dumps(format_text(labels[c.id]),ensure_ascii=False)}];')
    for e in a.connections:
        if e.source not in ids or e.target not in ids: continue
        label = _edge_caption(e, format_text)
        direction = ',dir=both' if e.direction == 'bidirectional' else ''
        lines.append(f'{ids[e.source]} -> {ids[e.target]} [label={json.dumps(label,ensure_ascii=False)}{direction}];')
    return '\n'.join(lines+['}'])


def render_report(final):
    architecture = final.architecture
    sources = source_labels(final.source_catalog)
    objects = object_labels(architecture.model_dump())
    format_text = presentation_formatter({**objects, **sources})

    def label(text):
        return html.escape(format_text(text))

    def list_items(items):
        return '<ul>' + ''.join(f'<li>{label(value)}</li>' for value in items) + '</ul>'

    findings = ''.join(
        f'<article><h3>{label(f.title)}</h3><p>{label(f.description)}</p><p>{label(f.recommended_action)}</p></article>'
        for f in final.analysis.findings
    )
    source_entries = ''.join(
        f'<dt>{html.escape(sources[entry["requirement_id"]])}</dt><dd>{html.escape(entry["text"])}</dd>'
        for entry in final.source_catalog
    )
    return f'''<!doctype html><html lang="tr"><meta charset="utf-8"><title>Analiz raporu</title>
<style>body{{font:16px system-ui;max-width:1000px;margin:32px auto;padding:20px}}dt{{font-weight:600}}dd{{margin:0 0 12px}}</style>
<h1>{label(architecture.system_name)}</h1><p>Mimari çalışma çıktısı — mühendis değerlendirmesi</p>
<p>İkinci tur: {final.review_status}. İnsan incelemesi gereklidir.</p>
<h2>Mühendislik önerileri ve bulguları</h2>{findings}
<h2>Bileşenler</h2>{list_items(objects[component.id] for component in architecture.components)}
<h2>Bağlantılar</h2>{list_items(objects[edge.id] for edge in architecture.connections)}
<h2>Varsayımlar</h2>{list_items(architecture.assumptions)}
<h2>TİD maddeleri</h2><dl>{source_entries}</dl></html>'''


def write_outputs(final,output_dir):
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    (out/'analysis_result.json').write_text(final.model_dump_json(indent=2),encoding='utf-8')
    (out/'system_model.json').write_text(final.architecture.model_dump_json(indent=2),encoding='utf-8')
    (out/'system_diagram.mmd').write_text(render_mermaid(final),encoding='utf-8')
    dot=render_dot(final);(out/'system_diagram.dot').write_text(dot,encoding='utf-8')
    try:
        from graphviz import Source
        Source(dot).render(filename=str(out/'system_diagram'),format='svg',cleanup=True)
    except Exception as exc:
        (out/'graphviz_error.txt').write_text('SVG export unavailable: '+str(exc),encoding='utf-8')
    (out/'report.html').write_text(render_report(final), encoding='utf-8')
