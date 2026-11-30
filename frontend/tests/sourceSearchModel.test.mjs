import test from "node:test";
import assert from "node:assert/strict";
import { initialSourceSearch, normalizeSourceSearch, sourceHitKey, sourceSearchPath, sourceSearchRequest, sourceSearchReturn } from "../src/features/documents/sourceSearchModel.ts";

const first = sourceSearchRequest("  蓝徽  ", "official");
const token = "a".repeat(64);
const hit = { document_id: "freeze-b2", document_name: "第二章.md", document_version: 2, document_role: "chapter",
  publication_status: "published", resolution_state: "confirmed", story_scope: "global", line_number: 121,
  narrative_scope: { timeline_key: "主线", release: { key: "初刊", ordinal: 2 }, branch: { path: ["北港"] }, activity_key: "夜巡", private: "hidden" },
  excerpt: "她举起蓝徽。", excerpt_has_before: false, excerpt_has_after: false, content_sha256: "b".repeat(64), content: "private remainder" };
const payload = { project_id: "project", q: "蓝徽", scope: "official", snapshot_token: token, items: [hit],
  page: { offset: 0, limit: 20, total: 1, has_more: false },
  scan: { eligible_documents: 121, scanned_documents: 120, partial: true, max_documents: 120, max_characters: 2_000_000 } };

test("only the POST body carries the literal query; pagination keeps the prior query, scope and token", () => {
  assert.equal(sourceSearchPath("project?/one"), "/api/v1/projects/project%3F%2Fone/source-search");
  assert.deepEqual(first, { q: "蓝徽", scope: "official", offset: 0, limit: 20 });
  const page = normalizeSourceSearch(payload, "project", first);
  assert.deepEqual(sourceSearchRequest("ditched query", "all", page, 20), { ...first, offset: 20, snapshot_token: token });
  assert.equal("snapshot_token" in sourceSearchRequest("蓝徽", "drafts"), false);
  assert.equal(page.scan.partial, true);
  assert.equal(page.page.has_more, false);
  assert.equal(page.activityKey, null);
});

test("activity search is explicit, echoed exactly, and retained by its own snapshot pages", () => {
  const request = sourceSearchRequest(" 蓝徽 ", "official", undefined, 0, "夜巡");
  assert.deepEqual(request, { q: "蓝徽", scope: "official", offset: 0, limit: 20, activity_key: "夜巡" });
  const taggedPayload = { ...payload, activity_key: "夜巡" };
  const page = normalizeSourceSearch(taggedPayload, "project", request);
  assert.equal(page.activityKey, "夜巡");
  assert.deepEqual(sourceSearchRequest("ignored", "all", page, 20),
    { q: "蓝徽", scope: "official", offset: 20, limit: 20, snapshot_token: token, activity_key: "夜巡" });
  for (const invalid of [
    payload,
    { ...taggedPayload, activity_key: "别的活动" },
    { ...taggedPayload, items: [{ ...hit, resolution_state: "inferred" }] },
    { ...taggedPayload, items: [{ ...hit, narrative_scope: { ...hit.narrative_scope, activity_key: "别的活动" } }] },
  ]) assert.throws(() => normalizeSourceSearch(invalid, "project", request), TypeError);
  assert.throws(() => normalizeSourceSearch({ ...payload, activity_key: "夜巡" }, "project", first), TypeError);
});

test("result integrity protects project, page and frozen hit, and retains only labelled narrative scope", () => {
  const page = normalizeSourceSearch(payload, "project", first);
  assert.equal(page.items[0].document_version, 2);
  assert.deepEqual(page.items[0].scopeLabels, ["时间线：主线", "发布版本：初刊（序号 2）", "分支：北港", "活动：夜巡"]);
  assert.doesNotMatch(JSON.stringify(page), /private|hidden/);
  for (const value of [
    { ...payload, project_id: "other" }, { ...payload, q: "different" }, { ...payload, snapshot_token: "broken" },
    { ...payload, items: [{ ...hit, document_version: 0 }] }, { ...payload, items: [{ ...hit, excerpt: "🌙".repeat(261) }] },
    { ...payload, page: { ...payload.page, offset: 20 } },
  ]) assert.throws(() => normalizeSourceSearch(value, "project", first), TypeError);
  assert.throws(() => normalizeSourceSearch(payload, "project", { ...first, snapshot_token: "c".repeat(64) }), TypeError);
  const state = { ...initialSourceSearch("owner"), scope: "official", query: "蓝徽", page, hit: { item: page.items[0], offset: 120 } };
  const returned = sourceSearchReturn(state);
  assert.equal(returned.page, page);
  assert.equal(returned.hit, null);
  assert.equal(returned.focusHit, sourceHitKey(page.items[0]));
});
