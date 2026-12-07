export function sourceName(project, id, original = false) {
  if (!original && project.source_labels?.[id])
    return project.source_labels[id];
  const catalog = project.original?.source_catalog || [];
  const index = catalog.findIndex((entry) => entry.requirement_id === id);
  return index >= 0
    ? catalog[index].original_id || `Kaynak ${index + 1}`
    : "Kaynak bulunamadı";
}
const escapeRegex = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
export function objectName(project, id, original = false) {
  const a = original
    ? project.original.architecture
    : project.state.architecture;
  const c = a.components.find((x) => x.id === id);
  if (c) return c.name;
  const e = a.connections.find((x) => x.id === id);
  return e
    ? `${a.components.find((c) => c.id === e.source)?.name || "Kaldırılmış başlangıç"} ${e.direction === "bidirectional" ? "↔" : "→"} ${a.components.find((c) => c.id === e.target)?.name || "Kaldırılmış hedef"}`
    : "Kaldırılmış öğe";
}
const projectLabels = new WeakMap();
const assumptionLabels = new WeakMap();

function makeFormatter(project, assumptionsOnly) {
  const assumptions = Object.fromEntries(
    (project.state.assumption_records || []).map((r) => [r.id, r.text]),
  );
  const labels = assumptionsOnly
    ? assumptions
    : {
        ...Object.fromEntries(
          (project.original?.source_catalog || []).map((source) => [
            source.requirement_id,
            sourceName(project, source.requirement_id, true),
          ]),
        ),
        ...project.source_labels,
        ...assumptions,
        ...Object.fromEntries(
          (project.original?.architecture?.connections || []).map((edge) => [
            edge.id,
            objectName(project, edge.id, true),
          ]),
        ),
        ...Object.fromEntries(
          [
            ...project.state.architecture.components,
            ...project.state.architecture.connections,
          ].map((o) => [o.id, objectName(project, o.id)]),
        ),
      };
  const keys = Object.keys(labels).sort((a, b) => b.length - a.length);
  const pattern = keys.length
    ? new RegExp(
        `(?<![\\w-])(${keys.map(escapeRegex).join("|")})(?![\\w-])`,
        "g",
      )
    : null;
  return (text) => (pattern ? text.replace(pattern, (id) => labels[id]) : text);
}

export function readableText(text, project, { assumptionsOnly = false } = {}) {
  const cache = assumptionsOnly ? assumptionLabels : projectLabels;
  if (!cache.has(project))
    cache.set(project, makeFormatter(project, assumptionsOnly));
  return cache
    .get(project)(text || "")
    .replace(/\bASM[-_][a-zA-Z0-9_-]+\b/g, "Varsayım");
}
