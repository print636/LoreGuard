import assert from 'node:assert/strict';
import test from 'node:test';
import {
  queryStoryKnowledge, storyKnowledgeEntries, storyKnowledgeCutoff, validStoryDateTime,
} from '../src/features/evidence/storyKnowledgeModel.ts';

const hash = 'a'.repeat(64);
function frozen(id, version, publish = 'published', scope = {}) {
  return { document_id: id, document_name: id + '.md', document_version: version,
    document_role: 'chapter', story_scope: 'global', content_sha256: hash,
    batch_role: publish === 'published' ? 'background' : 'target',
    context_explicit: true, narrative_context_payload_sha256: hash,
    narrative_context: { resolution_state: 'confirmed', publication_status: publish,
      authority_tier: publish === 'published' ? 'formal_record' : 'draft', scope_sha256: hash,
      scope: { schema_version: 1, timeline_key: 'main', ...scope } } };
}
const date = '1062-11-04 ';
const defaultFact = '东闸提前关闭';
function row(id, document, time, kind = 'knows', attrs = {}, quote = null) {
  return { id, kind, attrs: { document_role: 'chapter', story_scope: 'global', character: '温芷',
    fact: defaultFact, modality: 'asserted', source_scope: 'narrator', certainty: 'certain', time, ...attrs },
    evidence: { document_id: document, document_name: document + '.md', line_start: 5, line_end: 7,
      text: quote ?? `${time}，温芷听清了${defaultFact}的通知。` } };
}
function query(records, inputs, selected, anchor, cutoff, links) {
  return queryStoryKnowledge(storyKnowledgeEntries(records, inputs), new Set(selected), anchor, cutoff, links);
}
const ids = result => result.included.map(entry => entry.row.id);

test('flashback follows the story date, not later publication, filename, frozen order or document version', () => {
  const inputs = [
    frozen('01-first', 1, 'published', { release: { key: '2.1', ordinal: 21 } }),
    frozen('08-later-flashback', 3, 'published', { release: { key: '2.2', ordinal: 22 } }),
    frozen('09-draft', 2, 'draft'),
  ];
  const records = [
    row('bound', '01-first', date + '09:40', 'knowledge_constraint', {
      relation:'unknown_through', knowledge_scope:'whole_content', basis:'explicit',
    }, date + '09:40，温芷仍不知东闸提前关闭。'),
    row('back', '08-later-flashback', date + '09:45'),
    row('phone', '09-draft', date + '09:50', 'knowledge_constraint', {
      relation:'unknown_through', knowledge_scope:'channel_only', basis:'explicit',
    }, date + '09:50，温芷手机上仍未收到东闸提前关闭的通知。'),
    row('said', '09-draft', date + '09:47', 'claims_knows', { source_scope:'character_dialogue' }),
  ];
  const checked = records.map(r => r.id);
  const before = query(records, inputs, checked, 'bound', { recordId: 'bound' });
  assert.deepEqual(ids(before), ['bound']);
  assert.equal(before.later, 3);
  const at = query(records, inputs, checked, 'bound', { recordId: 'back' });
  assert.deepEqual(ids(at), ['bound', 'back']);
  assert.equal(at.included[1].version, 3);
  assert.equal(at.included[1].identity, '当次已发布背景');
  const after = query(records, inputs, checked, 'bound', { dateTime: date + '09:50' });
  assert.deepEqual(ids(after), ['bound', 'back', 'said', 'phone']);
  assert.deepEqual(after.included.map(item => item.kind), ['unknownThrough', 'acquired', 'claimed', 'channel']);
  assert.equal(after.included[3].identity, '当次待审新稿');
  assert.deepEqual(after.conflicts, []);
});

test('exact equality conflicts with unknown_through but not unknown_before; preserve both frozen sources', () => {
  const inputs = [frozen('old', 1), frozen('draft', 2, 'draft')];
  const time = date + '09:40';
  const observation = row('observe', 'draft', time);
  const bound = relation => row('limit', 'old', time, 'knowledge_constraint', {
    relation, knowledge_scope: 'whole_content', basis: 'explicit',
  }, time + (relation === 'unknown_before' ? '之前（不含此刻），温芷一直不知道东闸提前关闭。' :
      '截至此刻，温芷仍不知道东闸提前关闭。'));
  const compared = relation => query([observation, bound(relation)], inputs,
    ['observe', 'limit'], 'limit', { dateTime: time });
  assert.deepEqual(compared('unknown_through').conflicts, [{ positiveId: 'observe', constraintId: 'limit' }]);
  assert.equal(compared('unknown_before').included.length, 2);
  assert.deepEqual(compared('unknown_before').conflicts, []);
});

test('the author must explicitly include any same-name/same-message candidate, even in the same range', () => {
  const inputs = [frozen('selected-old', 1), frozen('selected-draft', 1, 'draft'),
    frozen('same-name-person', 5), frozen('branch', 1, 'published', { branch: { path: ['side'] } })];
  const t = date + '09:10';
  const rows = [
    row('limit', 'selected-old', t, 'knowledge_constraint', {
      relation: 'unknown_through', knowledge_scope: 'whole_content', basis: 'explicit',
    }, t + '，温芷并不知东闸提前关闭。'),
    row('heard', 'selected-draft', date + '06:20'),
    row('false-match', 'same-name-person', date + '06:00'),
    row('other-branch', 'branch', date + '06:00'),
  ];
  const empty = query(rows, inputs, [], 'limit', { dateTime: t });
  assert.deepEqual(ids(empty), []);
  const actual = query(rows, inputs, ['limit', 'heard', 'other-branch'], 'limit', { recordId: 'limit' });
  assert.deepEqual(ids(actual), ['heard', 'limit']);
  assert.deepEqual(actual.conflicts, [{ positiveId: 'heard', constraintId: 'limit' }]);
  assert.deepEqual(actual.unplaced.map(e => e.entry.row.id), ['other-branch']);
  assert.equal(actual.later, 0);
});

test('only server-supported direct comparisons admit clock-only evidence; no chaining or conflicting receipts', () => {
  const inputs = [frozen('first', 1), frozen('second', 1), frozen('third', 1), frozen('relative', 1)];
  const rows = [row('a', 'first', '09:40'), row('b', 'second', '09:45'),
    row('c', 'third', '09:50'), row('d', 'relative', '次日')];
  const links = [
    { left_id:'a', right_id:'b', order:-1, relation_ids:['verified-1'] },
    { left_id:'b', right_id:'c', order:-1, relation_ids:['verified-2'] },
  ];
  const run = provided => query(rows, inputs, ['a','b','c','d'], 'c', { recordId: 'c' }, provided);
  assert.deepEqual(ids(run([])), ['c']);
  assert.deepEqual(ids(run(links)), ['b','c']);
  assert.deepEqual(run(links).timeEvidenceIds, ['verified-2']);
  assert.deepEqual(run(links).unplaced.map(e => e.entry.row.id), ['a','d']);
  assert.deepEqual(ids(run([...links, { left_id:'c', right_id:'b', order:-1, relation_ids:['conflict'] }])), ['c']);
  assert.deepEqual(ids(query(rows, inputs, ['a','b','c','d'], 'c', { dateTime: date + '09:50' }, links)), []);
});

test('source identity, version, time span and scope are not reconstructed from display names', () => {
  const input = frozen('old', 2);
  const record = row('r', 'old', date + '09:40');
  assert.equal(storyKnowledgeEntries([record], [input])[0].version, 2);
  assert.deepEqual(storyKnowledgeEntries([record, record], [input]), []);
  assert.deepEqual(storyKnowledgeEntries([record], [input, input]), []);
  assert.deepEqual(storyKnowledgeEntries([record], [{ ...input, context_explicit: false }]), []);
  assert.deepEqual(storyKnowledgeEntries([record], [{ ...input, document_name:'latest.md' }]), []);
  const fake = row('r', 'old', '09:40', 'knows', {}, '19:40，温芷听清了东闸提前关闭。');
  assert.equal(storyKnowledgeCutoff(storyKnowledgeEntries([fake], [input])[0]), false);
  const partial = row('r', 'old', date + '09:40', 'knows', {}, date + '09:40:12，温芷听清。');
  assert.equal(storyKnowledgeCutoff(storyKnowledgeEntries([partial], [input])[0]), false);
  assert.equal(validStoryDateTime('1062-02-29 09:40'), false);
  assert.equal(validStoryDateTime('1064-02-29T09:40:12'), true);
  assert.equal(validStoryDateTime('1062-11-04 24:00'), false);
});

test('an earlier date borrowed from a different event stays unplaced instead of looking like an acquisition or a conflict', () => {
  const earlier = '1062-11-03 08:00';
  const inputs = [frozen('old', 1), frozen('draft', 2, 'draft')];
  const limit = row('limit', 'old', '1062-11-03 09:00', 'knowledge_constraint', {
    relation: 'unknown_through', knowledge_scope: 'whole_content', basis: 'explicit',
  }, '1062-11-03 09:00，温芷仍不知道东闸提前关闭。');
  const borrowed = row('borrowed', 'draft', earlier, 'knows', {},
    '1062-11-03 08:00，门房换班。\n1062-11-04 10:00，温芷得知东闸提前关闭。');
  const invalidAlone = row('invalid', 'draft', earlier, 'knows', {},
    '1062-11-03 08:00，门房换班。温芷得知东闸提前关闭。');
  const inputsAndRows = storyKnowledgeEntries([limit, borrowed, invalidAlone], inputs);
  assert.equal(inputsAndRows.length, 3);
  assert.equal(storyKnowledgeCutoff(inputsAndRows[1]), false);
  assert.equal(storyKnowledgeCutoff(inputsAndRows[2]), false);
  const got = queryStoryKnowledge(inputsAndRows, new Set(['limit', 'borrowed', 'invalid']), 'limit', { recordId: 'limit' });
  assert.deepEqual(ids(got), ['limit']);
  assert.deepEqual(got.conflicts, []);
  assert.deepEqual(got.unplaced.map(x => x.entry.row.id), ['borrowed', 'invalid']);
  assert.match(got.unplaced[0].entry.row.evidence.text, /门房换班[\s\S]*温芷得知/);
});

test('an explicit adjacent reference to the unique story moment is compatible, without crossing a line or another time', () => {
  const time = date + '09:10';
  const inputs = [frozen('old', 1)];
  const attributes = { relation:'unknown_through', knowledge_scope:'whole_content', basis:'explicit' };
  const check = quote => {
    const candidate = row('limit', 'old', time, 'knowledge_constraint', attributes, quote);
    return storyKnowledgeCutoff(storyKnowledgeEntries([candidate], inputs)[0]);
  };
  const first = time + '，交班室里还点着一盏旧灯。';
  const anchored = '直到此刻，温芷仍不知道东闸提前关闭。';
  assert.equal(check(first + anchored), true);
  assert.equal(check(first + '\n' + anchored), false);
  assert.equal(check(first + '温芷仍不知道东闸提前关闭。'), false);
  assert.equal(check(first + '09:15，另一处歇业。' + anchored), false);
  assert.equal(check(first + '在院里又等了很久。' + anchored), false);
});
