import test from "node:test";
import assert from "node:assert/strict";
import {
  baselineBuildSummary,
  hasReadyCharacterBaseline,
  normalizeCharacterBaselineStatus,
} from "../src/features/workflow/baselineStatus.ts";
import { baselineEmptyMessage } from "../src/features/workflow/baselineEmpty.ts";

function status(overrides = {}) {
  return {
    total_characters: 142,
    confirmed_trait_count: 3,
    pending_candidate_count: 206,
    baseline_run_id: "run-current",
    baseline_run_status: "completed",
    model_coverage: "full",
    coverage_detail: null,
    readiness: "ready",
    ...overrides,
  };
}

test("project-wide baseline counts do not inherit the first character page limit", () => {
  const parsed = normalizeCharacterBaselineStatus(status());
  assert.equal(parsed.total_characters, 142);
  assert.equal(parsed.pending_candidate_count, 206);
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, parsed), true);
});

test("pending candidates warn but do not make confirmed traits authoritative by association", () => {
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, status({ pending_candidate_count: 999 })), true);
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, status({ confirmed_trait_count: 0 })), false);
});

test("empty baseline details use only supported checks for this run", () => {
  const normalized = (checks) => normalizeCharacterBaselineStatus(status({ baseline_evidence_checks: checks })).baseline_evidence_checks;
  const expected = baselineEmptyMessage("evidence_unconfirmed");
  for (const checks of [undefined, null, "actor", ["unknown", "__proto__", 4]]) {
    assert.deepEqual(baselineEmptyMessage("evidence_unconfirmed", normalized(checks)), expected);
  }
  const checks = normalized(["object_relation", "actor", "actor", "unknown"]);
  assert.deepEqual(checks, ["actor", "object_relation"]);
  assert.deepEqual(baselineEmptyMessage("no_candidates", checks), baselineEmptyMessage("no_candidates"));
});

test("stale, incomplete, rules-only or unavailable baseline never unlocks review", () => {
  assert.equal(hasReadyCharacterBaseline({ id: "run-other" }, status()), false);
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, status({ model_coverage: "partial" })), false);
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, status({ model_coverage: "rules_only" })), false);
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, status({ readiness: "not_generated" })), false);
  assert.equal(hasReadyCharacterBaseline(null, status()), false);
});

test("matching partial status explains the same baseline without promoting candidates or leaking diagnostic fields", () => {
  const parsed = normalizeCharacterBaselineStatus(status({
    model_coverage: "partial", pending_candidate_count: 4,
    build_diagnostics: {
      chunks: { planned: 3, completed: 2 },
      reasons: [
        { code: "object_evidence_unverified", count: 8, raw_detail: "not public" },
        { code: "object_evidence_unverified", count: 9000 },
        { code: "budget_limited" }, { code: "unknown_code", count: 5 }, { code: "__proto__" },
      ],
      document_id: "must-not-be-shown",
    },
  }));
  assert.equal(parsed.pending_candidate_count, 4);
  assert.equal(parsed.confirmed_trait_count, 3);
  assert.deepEqual(parsed.build_diagnostics, {
    chunks: { planned: 3, completed: 2 },
    reasons: [{ code: "object_evidence_unverified", count: 8 }, { code: "budget_limited" }],
  });
  assert.deepEqual(baselineBuildSummary(parsed.build_diagnostics), {
    progress: "本次建档已完成 2 / 3 个资料分段。",
    reasons: ["部分描述涉及的对象还未按原文核实。", "受本次模型调用的预算限制，部分资料未处理完。"],
  });
  assert.equal(hasReadyCharacterBaseline({ id: "run-current" }, parsed), false);
});

test("full, legacy or contradictory diagnostics do not suggest causes or progress", () => {
  const build_diagnostics = { chunks: { planned: 2, completed: 4 }, reasons: [{ code: "other-model-says" }] };
  assert.equal(normalizeCharacterBaselineStatus(status({ build_diagnostics })).build_diagnostics, undefined);
  assert.equal(normalizeCharacterBaselineStatus(status({ model_coverage: "partial" })).build_diagnostics, undefined);
  const invalid = normalizeCharacterBaselineStatus(status({ model_coverage: "partial", build_diagnostics }));
  assert.deepEqual(baselineBuildSummary(invalid.build_diagnostics), { progress: null, reasons: [] });
});

test("malformed or contradictory baseline summaries fail closed", () => {
  for (const malformed of [
    status({ total_characters: -1 }),
    status({ confirmed_trait_count: "3" }),
    status({ pending_candidate_count: NaN }),
    status({ baseline_run_id: null }),
    status({ baseline_run_status: null }),
    status({ model_coverage: "unverified" }),
    status({ readiness: "complete" }),
  ]) {
    assert.throws(() => normalizeCharacterBaselineStatus(malformed), TypeError);
  }
  assert.equal(normalizeCharacterBaselineStatus(status({ model_coverage: "rules_only" })).model_coverage, "rules_only");
});
