"""Human-readable references for reports and document exports."""
import re


_GENERATED_LABELS = [
    (r'(?:R--[\w-]+(?:~\d+)?|R-[a-f0-9]{12}(?:~\d+)?|TID_[a-f0-9]{8})', 'TİD maddesi'),
    (r'ASM[-_][\w-]+', 'Varsayım'),
    (r'component_[a-f0-9]{8}', 'Bileşen'),
    (r'if_(?:[a-f0-9]{8}|\d{3,})(?:_\d+)?', 'Bağlantı'),
    (r'(?:review|finding)_[a-f0-9]{8,32}', 'Bulgu'),
]
_GENERATED_REFERENCE = re.compile(
    r'(?<![\w~-])(?:' + '|'.join(pattern for pattern, _ in _GENERATED_LABELS) + r')(?![\w~-])',
    re.IGNORECASE,
)
_FLOW_TYPES = {
    'data': 'Veri', 'power': 'Güç', 'control': 'Kontrol', 'communication': 'Haberleşme',
    'mechanical': 'Mekanik', 'thermal': 'Termal',
}


def generated_label(value):
    return next((label for pattern, label in _GENERATED_LABELS if re.fullmatch(pattern, value or '', re.IGNORECASE)), None)


def presentation_formatter(labels):
    values = [value for value in sorted(labels, key=len, reverse=True) if value]
    pattern = re.compile(r'(?<![\w~-])(' + '|'.join(map(re.escape, values)) + r')(?![\w~-])') if values else None

    def format_text(text):
        text = text or ''
        def replacement(match):
            key = match[0]
            label = labels[key]
            if label.startswith(key) and text.startswith(label, match.start()):
                return key
            return label

        resolved = pattern.sub(replacement, text) if pattern else text
        return _GENERATED_REFERENCE.sub(lambda match: generated_label(match[0]), resolved)

    return format_text


def readable(text, labels):
    return presentation_formatter(labels)(text)


def source_labels(catalog):
    labels = {}
    for number, source in enumerate(catalog, 1):
        location = ', '.join(
            f'Mühendis eklemesi · Madde {number}' if entry.startswith('engineer:') else
            entry.replace('line:', 'Satır ').replace('page:', 'Sayfa ')
            .replace('paragraph:', 'Paragraf ').replace('table:', 'Tablo ')
            .replace('row:', 'Satır ').replace('/', ' · ')
            for entry in source.get('locations', [])
        )
        original_id = source.get('original_id')
        if generated_label(original_id):
            original_id = None
        labels[source['requirement_id']] = ' · '.join(filter(None, (original_id, location or f'Kaynak {number}')))
    return labels


def object_labels(architecture):
    names = {
        component['id']: ('Bileşen' if generated_label(component['name']) else readable(component['name'], {}))
        for component in architecture['components']
    }
    connections = {}
    for edge in architecture['connections']:
        start = names.get(edge['source'], 'Başlangıç bileşeni')
        end = names.get(edge['target'], 'Hedef bileşen')
        arrow = '↔' if edge.get('direction') == 'bidirectional' else '→'
        caption = next(
            (value for value in (edge.get('label'), edge.get('protocol')) if value and not generated_label(value)),
            _FLOW_TYPES.get(edge.get('type')),
        )
        connections[edge['id']] = f'{start} {arrow} {end}' + (f' · {readable(caption, {})}' if caption else '')
    return {**names, **connections}
