import test from "node:test";
import assert from "node:assert/strict";
import { readableText } from "../src/review-labels.js";

test("assistant and history use assumption text while keeping internal identities untouched", () => {
  const project = {
    source_labels: { "G-01": "Satır 1" },
    state: {
      architecture: { components: [], connections: [] },
      assumption_records: [
        { id: "ASM-5c0c02dac9e3", text: "Güç kaynağı yedeklidir." },
      ],
    },
  };
  assert.equal(
    readableText("ASM-5c0c02dac9e3 için G-01 incelendi.", project),
    "Güç kaynağı yedeklidir. için Satır 1 incelendi.",
  );
  assert.equal(
    readableText("Yeni öneri ASM_ab123cd4", project),
    "Yeni öneri Varsayım",
  );
  assert.equal(
    readableText("G-01 / ASM-5c0c02dac9e3", project, { assumptionsOnly: true }),
    "G-01 / Güç kaynağı yedeklidir.",
  );
  assert.equal(project.state.assumption_records[0].id, "ASM-5c0c02dac9e3");
});

test("chat renders endpoint names and original source locations for generated IDs", () => {
  const architecture = {
    components: [{id:"u1", name:"Sayaç"}, {id:"u2", name:"Ekran"}],
    connections: [{id:"edge-123", source:"u1", target:"u2"}],
  };
  const project = {
    original: {architecture, source_catalog:[{requirement_id:"R-aa0011223344"}]},
    state: {architecture},
    source_labels: {"R-aa0011223344":"Satır 3"},
  };
  assert.equal(readableText("edge-123 (R-aa0011223344)", project), "Sayaç → Ekran (Satır 3)");
  assert.equal(readableText("edge-123-suffix", project), "edge-123-suffix");
});
