import test from "node:test";
import assert from "node:assert/strict";
import { objectName, readableText, sourceName } from "../src/review-labels.js";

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
    components: [
      { id: "u1", name: "Sayaç" },
      { id: "u2", name: "Ekran" },
    ],
    connections: [{ id: "edge-123", source: "u1", target: "u2" }],
  };
  const project = {
    original: {
      architecture,
      source_catalog: [{ requirement_id: "R-aa0011223344" }],
    },
    state: { architecture },
    source_labels: { "R-aa0011223344": "Satır 3" },
  };
  assert.equal(
    readableText("edge-123 (R-aa0011223344)", project),
    "Sayaç → Ekran (Satır 3)",
  );
  assert.equal(readableText("edge-123-suffix", project), "edge-123-suffix");
});

test("saved notes resolve current, retired, and unmapped references without altering identifiers", () => {
  const source = {
    requirement_id: "R-4b993fde001a",
    locations: ["page:2/paragraph:3"],
  };
  const documentNumber = {
    requirement_id: "TID-10",
    original_id: "TID-10",
    locations: ["line:8"],
  };
  const architecture = {
    components: [
      { id: "u1", name: "Sayaç" },
      { id: "u2", name: "Ekran" },
    ],
    connections: [
      {
        id: "if_aabbccdd",
        source: "u1",
        target: "u2",
        direction: "bidirectional",
        label: "Ölçüm",
      },
    ],
  };
  const project = {
    state: {
      architecture,
      source_catalog: [documentNumber],
      retired_sources: [source],
      assumption_records: [
        { id: "ASM-aabbccdd", text: "if_aabbccdd için TID-10 incelendi." },
      ],
    },
  };
  assert.equal(objectName(project, "if_aabbccdd"), "Sayaç ↔ Ekran · Ölçüm");
  assert.equal(
    sourceName(project, source.requirement_id),
    "Kaldırılmış TİD maddesi · Sayfa 2 · Paragraf 3",
  );
  assert.equal(
    readableText("ASM-aabbccdd", project),
    "Sayaç ↔ Ekran · Ölçüm için TID-10 · Satır 8 incelendi.",
  );
  const displayed = readableText("TID-10 ve R--2bsdkjsahdkjahsjdh", project);
  assert.equal(displayed, "TID-10 · Satır 8 ve TİD maddesi");
  assert.equal(readableText(displayed, project), displayed);
  assert.equal(
    project.state.assumption_records[0].text,
    "if_aabbccdd için TID-10 incelendi.",
  );
});
