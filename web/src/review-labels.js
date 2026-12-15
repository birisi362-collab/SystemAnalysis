const generatedLabels = [
  [
    /^(?:R--[\w-]+(?:~\d+)?|R-[a-f0-9]{12}(?:~\d+)?|TID_[a-f0-9]{8})$/i,
    "TİD maddesi",
  ],
  [/^ASM[-_][\w-]+$/i, "Varsayım"],
  [/^component_[a-f0-9]{8}$/i, "Bileşen"],
  [/^if_(?:[a-f0-9]{8}|\d{3,})(?:_\d+)?$/i, "Bağlantı"],
  [/^(?:review|finding)_[a-f0-9]{8,32}$/i, "Bulgu"],
];
const generatedPattern = new RegExp(
  `(?<![\\w~-])(?:${generatedLabels.map(([pattern]) => pattern.source.slice(1, -1)).join("|")})(?![\\w~-])`,
  "gi",
);
const generatedLabel = (id) =>
  generatedLabels.find(([pattern]) => pattern.test(id))?.[1];
const hideGenerated = (text) =>
  text.replace(generatedPattern, (id) => generatedLabel(id));
const escapeRegex = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function sourceLocation(source, index) {
  const location = (source.locations || [])
    .map((item) =>
      item
        .replace(
          /(line|page|paragraph|table|row):/g,
          (_, type) =>
            ({
              line: "Satır ",
              page: "Sayfa ",
              paragraph: "Paragraf ",
              table: "Tablo ",
              row: "Satır ",
            })[type],
        )
        .replaceAll("/", " · "),
    )
    .join(", ");
  const number =
    source.original_id && !generatedLabel(source.original_id)
      ? source.original_id
      : "";
  return [number, location || `Kaynak ${index + 1}`]
    .filter(Boolean)
    .join(" · ");
}

export function sourceName(project, id, original = false) {
  const current = project?.state?.source_catalog || [];
  const initial = project?.original?.source_catalog || [];
  if (!original && project?.source_labels?.[id])
    return hideGenerated(project.source_labels[id]);
  for (const catalog of original ? [initial] : [current, initial]) {
    const index = catalog.findIndex((entry) => entry.requirement_id === id);
    if (index >= 0) return sourceLocation(catalog[index], index);
  }
  const retired = project?.state?.retired_sources?.find(
    (entry) => entry.requirement_id === id,
  );
  return retired
    ? `Kaldırılmış TİD maddesi · ${sourceLocation(retired, 0)}`
    : generatedLabel(id) || "Kaynak bulunamadı";
}

export function componentName(component) {
  const name = component?.name?.trim();
  return name && !generatedLabel(name) ? hideGenerated(name) : "Bileşen";
}

export function connectionName(connection, components, detail = true) {
  const from = components.find((c) => c.id === connection.source);
  const to = components.find((c) => c.id === connection.target);
  const ends = `${from ? componentName(from) : "Başlangıç bileşeni"} ${connection.direction === "bidirectional" ? "↔" : "→"} ${to ? componentName(to) : "Hedef bileşen"}`;
  const kinds = {
    data: "Veri",
    power: "Güç",
    control: "Kontrol",
    communication: "Haberleşme",
    mechanical: "Mekanik",
    thermal: "Termal",
  };
  const label =
    [connection.label, connection.protocol].find(
      (value) => value?.trim() && !generatedLabel(value.trim()),
    ) || kinds[connection.type];
  return detail && label ? `${ends} · ${hideGenerated(label)}` : ends;
}

export function objectName(project, id, original = false) {
  const current = project.state.architecture;
  const initial = project.original?.architecture;
  for (const architecture of original ? [initial] : [current, initial]) {
    const c = architecture?.components.find((item) => item.id === id);
    if (c) return componentName(c);
    const e = architecture?.connections.find((item) => item.id === id);
    if (e) return connectionName(e, architecture.components);
  }
  return generatedLabel(id) || "Kaldırılmış öğe";
}

const projectLabels = new WeakMap();
const assumptionLabels = new WeakMap();

function makeReplacer(labels) {
  const keys = Object.keys(labels)
    .filter(Boolean)
    .sort((a, b) => b.length - a.length);
  if (!keys.length) return hideGenerated;
  const pattern = new RegExp(
    `(?<![\\w~-])(${keys.map(escapeRegex).join("|")})(?![\\w~-])`,
    "g",
  );
  return (text) =>
    hideGenerated(
      text.replace(pattern, (id, _capture, offset) =>
        labels[id].startsWith(id) && text.startsWith(labels[id], offset)
          ? id
          : labels[id],
      ),
    );
}

function makeFormatter(project, assumptionsOnly) {
  const labels = Object.create(null);
  const state = project.state;
  for (const architecture of [
    project.original?.architecture,
    state.architecture,
  ]) {
    for (const component of architecture?.components || [])
      labels[component.id] = componentName(component);
    for (const connection of architecture?.connections || [])
      labels[connection.id] = connectionName(
        connection,
        architecture.components,
      );
  }
  for (const source of [
    ...(project.original?.source_catalog || []),
    ...(state.retired_sources || []),
    ...(state.source_catalog || []),
  ])
    labels[source.requirement_id] = sourceName(project, source.requirement_id);
  Object.assign(labels, project.source_labels);
  const base = makeReplacer(labels);
  const assumptions = Object.fromEntries(
    (state.assumption_records || []).map((record) => [
      record.id,
      base(record.text),
    ]),
  );
  for (const finding of [
    ...(project.original?.analysis?.findings || []),
    ...(state.analysis?.findings || []),
  ])
    labels[finding.id] = base(finding.title || "Bulgu");
  const display = assumptionsOnly
    ? assumptions
    : Object.assign(labels, assumptions);
  return makeReplacer(display);
}

export function readableText(text, project, { assumptionsOnly = false } = {}) {
  if (!project?.state) return hideGenerated(text || "");
  const cache = assumptionsOnly ? assumptionLabels : projectLabels;
  if (!cache.has(project))
    cache.set(project, makeFormatter(project, assumptionsOnly));
  return cache.get(project)(text || "");
}
