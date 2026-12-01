import assert from "node:assert/strict";
import test from "node:test";
import { describeReportExtractionScope } from "../src/reportExtractionScope.ts";

const ids = ["h", "a", "b"];
const targets = ["a", "b"];
const frozen = ids.map((document_id, n) => ({
  document_id, document_version: 1, batch_role: n ? "target" : "background",
  content_sha256: String(n + 1).repeat(64),
}));
function diagnostic(batch = false) {
  const counts = batch ? [1, 1, 1] : [1, 2, 1];
  const provider_calls = Array.from({ length: batch ? 1 : 4 }, () =>
    ({ purpose: "extract", status: "success", http_status: 200 }));
  return {
    input_snapshot: { immutable: true, documents: structuredClone(frozen) },
    chunking: { documents: ids.map((document_id, i) => ({ document_id, chunk_count: counts[i] })) },
    model: {
      batch_used: batch, batch_document_count: batch ? 3 : 0, enabled: true, configured: true, used: true,
      succeeded_chunks: batch ? 3 : 4, provider_calls,
      documents: ids.map((document_id, i) => ({
        document_id, batch_used: batch, batch_document_count: batch ? 3 : 0,
        total_chunks: counts[i], attempted_chunks: counts[i], succeeded_chunks: counts[i],
        failed_chunks: 0, skipped_chunks: 0, empty_response_chunks: 0,
      })),
    },
  };
}
const describe = (data) => describeReportExtractionScope(frozen, targets, data);
const unavailable = /组织方式暂无法核实/;

test("separately executed chunks report one rule check, not a shared model context", () => {
  assert.match(describe(diagnostic()), /分稿或分块抽取.*同一次规则核对.*不表示模型同时读到所有稿件/);
});
test("a successful group can process three planned chunks with one logical request", () => {
  assert.match(describe(diagnostic(true)), /有合批抽取记录.*不表示每章/);
});
test("an attempted batch without successful chunks is neither proof of splitting nor shared reading", () => {
  const d = diagnostic(true);
  d.model.provider_calls = [{ purpose: "extract", status: "failure", http_status: 503 }];
  d.model.documents[1].succeeded_chunks = 0;
  d.model.documents[1].failed_chunks = 1;
  d.model.succeeded_chunks = 2;
  assert.match(describe(d), unavailable);
});
test("old or partial receipt cannot make batch_used=false proof of separate reading", () => {
  assert.equal(describeReportExtractionScope(frozen, ["a"], diagnostic()), null);
  assert.match(describe(undefined), unavailable);
  const partial = diagnostic();
  partial.model.provider_calls = null;
  assert.match(describe(partial), unavailable);
  const empty = diagnostic();
  empty.model.documents[2].empty_response_chunks = 1;
  assert.match(describe(empty), unavailable);
  const withoutModel = diagnostic();
  withoutModel.model.used = false;
  assert.match(describe(withoutModel), unavailable);
});
test("wrong frozen revision, hash, and duplicate identity quietly stay unknown", () => {
  const wrongRevision = diagnostic();
  wrongRevision.input_snapshot.documents[1].document_version = 2;
  assert.match(describe(wrongRevision), unavailable);
  const wrongHash = diagnostic();
  wrongHash.input_snapshot.documents[1].content_sha256 = "e".repeat(64);
  assert.match(describe(wrongHash), unavailable);
  const duplicate = diagnostic();
  duplicate.model.documents[2].document_id = "a";
  assert.match(describe(duplicate), unavailable);
});
test("successful repair is not proof of extra extraction", () => {
  const d = diagnostic();
  d.model.provider_calls[3].purpose = "repair";
  assert.match(describe(d), unavailable);
});
