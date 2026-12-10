import test from "node:test";
import assert from "node:assert/strict";
import { tokenValue, tokenTotal, callPhase } from "../src/transport-metrics.js";

test("unreported tokens never appear as zero", () => {
  assert.equal(tokenValue(null), "Sağlayıcı bildirmedi");
  assert.equal(tokenValue(undefined), "Sağlayıcı bildirmedi");
  assert.equal(tokenValue(0), "0");
});

test("partial reported usage is identified as an incomplete total", () => {
  const detail = {
    token_usage: { prompt_tokens: 100 },
    token_usage_coverage: { prompt_tokens: 1 },
    transport_attempts: 2,
  };
  assert.match(tokenTotal(detail, "prompt_tokens"), /1\/2.*toplam eksik/);
  assert.equal(tokenTotal(detail, "completion_tokens"), "Sağlayıcı bildirmedi");
  detail.token_usage_coverage.prompt_tokens = 2;
  assert.equal(tokenTotal(detail, "prompt_tokens"), "100");
  assert.equal(callPhase("waiting_response"), "HTTP yanıtı bekleniyor");
});
