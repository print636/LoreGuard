import test from "node:test";
import assert from "node:assert/strict";
import { userGuideTopics } from "../src/features/help/userGuideContent.ts";

test("guide has exactly the six stable entry-point destinations", () => {
  assert.deepEqual(userGuideTopics.map((topic) => topic.id), ["start", "materials", "characters", "review", "report", "coverage"]);
  assert.equal(new Set(userGuideTopics.map((topic) => topic.title)).size, userGuideTopics.length);
});

test("every guide destination has readable headings and populated text blocks", () => {
  for (const topic of userGuideTopics) {
    assert.ok(topic.title.trim() && topic.summary.trim(), topic.id);
    assert.ok(topic.blocks.length > 0, topic.id);
    assert.equal(new Set(topic.blocks.map((block) => block.title)).size, topic.blocks.length, topic.id);
    for (const block of topic.blocks) {
      assert.ok(block.title.trim(), topic.id);
      const populated = [block.paragraphs, block.steps, block.points].filter((list) => list !== undefined);
      assert.ok(populated.length > 0, `${topic.id}: ${block.title}`);
      for (const list of populated) {
        assert.ok(Array.isArray(list) && list.length > 0, block.title);
        assert.ok(list.every((text) => typeof text === "string" && text.trim()), block.title);
      }
    }
  }
});

test("guide data stays plain local copy, without HTML, remote links or action descriptors", () => {
  for (const topic of userGuideTopics) {
    assert.deepEqual(Object.keys(topic).sort(), ["blocks", "id", "summary", "title"]);
    for (const block of topic.blocks) {
      assert.ok(Object.keys(block).every((key) => ["title", "paragraphs", "steps", "points", "readingLink"].includes(key)));
    }
  }
  const text = JSON.stringify(userGuideTopics);
  assert.doesNotMatch(text, /<\/?[a-z][^>]*>|https?:\/\/|javascript:|data:text\/html/i);
});

test("the two starting routes share only one action-free guide link", () => {
  const intro = userGuideTopics[0].blocks[0];
  assert.match(intro.paragraphs[0], /短体验.*薄雾渡口/);
  assert.match(intro.paragraphs[1], /完整路线.*潮灯馆/);
  assert.match(intro.paragraphs[2], /不需要登录.*静默海域/);
  assert.deepEqual(userGuideTopics.flatMap(topic => topic.blocks).filter(block => block.readingLink).map(block => block.readingLink), [
    { label: "阅读《潮灯馆》完整路线（新标签页）", href: "/guides/author-trial.html" },
  ]);
});

test("the workbench guide distinguishes guest navigation from instructions inside a work", () => {
  const firstUse = userGuideTopics.find((topic) => topic.id === "start");
  assert.match(firstUse.blocks[0].paragraphs.join(" "), /访客空工作区.*项目与文档.*文稿校验.*进入实际作品后.*文稿与资料.*准备审查/);
  assert.match(firstUse.blocks[1].steps.join(" "), /文稿与资料.*核对资料身份.*准备审查.*核对本次用稿/);
  const actionSteps = userGuideTopics.flatMap((topic) => topic.blocks).flatMap((block) => block.steps ?? []);
  assert.doesNotMatch(actionSteps.join(" "), /“项目与文档”|“文稿校验”/);
});
