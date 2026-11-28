import test from "node:test";
import assert from "node:assert/strict";
import { revisionPacketFailure, revisionPacketRequest } from "../src/features/source-materials/revisionPacketModel.ts";
import { sourceMaterialsBlob } from "../src/features/source-materials/sourceMaterialsModel.ts";

const reportIssues = [{ id: "first", title: "private title" }, { id: "chosen", title: "selected story detail" }];
const reportInputs = [{ document_id: "outline-v1", document_name: "private outline" }, { document_id: "draft-v2", document_name: "chapter" }];
const request = (issues, documents) => revisionPacketRequest("report/?name", reportIssues, reportInputs, new Set(issues), new Set(documents));

test("revision bundle sends only explicitly picked report issue and frozen input identities", () => {
  const result = request(["chosen"], ["draft-v2"]);
  assert.equal(result.path, "/api/v1/analysis-runs/report%2F%3Fname/revision-packet.zip");
  assert.deepEqual(JSON.parse(result.body), { issue_ids: ["chosen"], document_ids: ["draft-v2"] });
  assert.throws(() => request([], ["draft-v2"]));
  assert.throws(() => request(["chosen"], []));
  assert.throws(() => request(["unlisted-clue"], ["draft-v2"]));
  assert.throws(() => request(["chosen"], ["draft-v3"]));
});

test("revision-specific rejection is recoverable text and cannot become a ZIP download", async () => {
  for (const [status, code, reason] of [
    [409, "revision_packet_issues_unavailable", /报告中核对/],
    [413, "revision_packet_too_large", /减少问题/],
    [413, "source_materials_too_large", /20 MiB/],
  ]) {
    const response = Response.json({ detail: { code, message: "private backend detail" } }, { status });
    await assert.rejects(sourceMaterialsBlob(response, revisionPacketFailure), error => {
      assert.match(error.message, reason);
      assert.doesNotMatch(error.message, /private backend detail/);
      return true;
    });
  }
});
