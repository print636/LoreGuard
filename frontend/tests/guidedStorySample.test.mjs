import assert from "node:assert/strict";
import test from "node:test";
import {
  parseStorySampleReceipt, pendingStorySampleKey, rememberStorySampleGuide, savePendingStorySample,
  showStorySampleGuide, storySampleCreationFailure, storySampleDraftName, storySampleHistoryName, storySampleRevisionPath,
} from "../src/features/projects/guidedStorySampleModel.ts";
import { publicEntryActions, publicEntryAuthHref } from "../src/app/publicEntry.ts";

const owner = { userId: "x", workspaceId: "one" };

function fakeTab() {
  const values = new Map();
  return { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
}

test("only the signed-in author's initiated operation can be recovered in this tab, with the same key", () => {
  const tab = fakeTab();
  assert.equal(pendingStorySampleKey(owner, tab), null);
  savePendingStorySample(owner, "same-operation", tab);
  assert.equal(pendingStorySampleKey(owner, tab), "same-operation");
  assert.equal(pendingStorySampleKey({ ...owner, userId: "other" }, tab), null);
  assert.equal(pendingStorySampleKey({ ...owner, workspaceId: "other" }, tab), null);
  assert.equal(pendingStorySampleKey(owner, fakeTab()), null);
  savePendingStorySample(owner, null, tab);
  assert.equal(pendingStorySampleKey(owner, tab), null);
  assert.equal(publicEntryActions.guided_sample.returnTo, "/app");
  assert.equal(publicEntryAuthHref("login", publicEntryActions.guided_sample.returnTo), "/login?returnTo=%2Fapp");
});

test("unknown submissions cannot be misrepresented as definitely failed after a later rejection", () => {
  assert.equal(storySampleCreationFailure(null, null, false).state, "unknown");
  assert.equal(storySampleCreationFailure(502, null, false).state, "unknown");
  assert.equal(storySampleCreationFailure(403, null, false).state, "failed");
  assert.equal(storySampleCreationFailure(403, null, true).state, "unknown");
  assert.equal(storySampleCreationFailure(409, { detail: { code: "story_sample_operation_conflict" } }, false).state, "unknown");
  const missing = { detail: { code: "story_sample_unavailable" } };
  assert.equal(storySampleCreationFailure(503, missing, false).state, "failed");
  assert.equal(storySampleCreationFailure(503, missing, true).state, "unknown");
});

test("a verified response identifies both starting drafts and no separately imported revision", () => {
  const result = { id: "sample-project", name: "薄雾渡口 · 原创体验", document_count: 2, deduplicated: true,
    documents: {
      history: { document_id: "story-history", filename: storySampleHistoryName, version: 1 },
      draft_v1: { document_id: "story-draft", filename: storySampleDraftName, version: 1 },
    } };
  assert.equal(parseStorySampleReceipt(result).id, "sample-project");
  assert.equal(parseStorySampleReceipt({ ...result, id: "../other" }), null);
  assert.equal(parseStorySampleReceipt({ ...result, document_count: 3 }), null);
  assert.equal(parseStorySampleReceipt({ ...result, documents: { ...result.documents, draft_v1: result.documents.history } }), null);
  assert.equal(parseStorySampleReceipt({ ...result, documents: { ...result.documents, draft_v1: { ...result.documents.draft_v1, version: 2 } } }), null);
  assert.match(storySampleRevisionPath, /\/files\/revision-v2$/);
});

test("the sample guide hint is scoped per project, account and tab and is not required for public instructions", () => {
  const tab = fakeTab();
  assert.equal(showStorySampleGuide(owner, "sample-project", "?sample=foggy-ferry", tab), true);
  assert.equal(showStorySampleGuide(owner, "sample-project", "?sample=other", tab), false);
  rememberStorySampleGuide(owner, "sample-project", tab);
  assert.equal(showStorySampleGuide(owner, "sample-project", "", tab), true);
  assert.equal(showStorySampleGuide(owner, "other-project", "", tab), false);
  assert.equal(showStorySampleGuide({ ...owner, workspaceId: "other" }, "sample-project", "", tab), false);
});
