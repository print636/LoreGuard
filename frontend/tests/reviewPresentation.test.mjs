import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clarificationKindName, completedResultPaths, recordDeveloperFields,
  filterRecordsForReview, summarizeRecord, visualizationPath, recordKindName,
  knowledgeRecordSnapshotVersion, tentativeSourceWording,
} from '../src/reviewPresentation.ts';

const evidence = {document_id:'d1', document_name:'chapter.md', line_start:7,
  line_end:7, text:'林澈的身份是领航员。'};

test('item states distinguish observation custody transfer and uncertainty without proof fields', () => {
  const row = {id:'item', kind:'item', evidence, attrs:{item:'铜钥匙', owner:'林澈', time:'12:00'}};
  const summaries = Object.fromEntries(['observed_possession','custody','transfer','retained_custody','unclear'].map(state_kind =>
    [state_kind, summarizeRecord({...row, attrs:{...row.attrs, state_kind, transfer_from:'乔予', through_time:'13:00'}})]));
  assert.match(summaries.observed_possession, /观察到.*不代表已核实交接/);
  assert.match(summaries.custody, /由林澈保管/);
  assert.match(summaries.transfer, /乔予将铜钥匙交给林澈/);
  assert.match(summaries.retained_custody, /截至13:00.*明确未交给别人/);
  assert.match(summaries.unclear, /尚未核清/);
  assert.equal(summarizeRecord(row), '12:00，铜钥匙由林澈持有');
  assert.doesNotMatch(Object.values(summaries).join(''), /state_kind|semantic_state|payload_sha256|所有权/);
});

test('record card uses a natural summary and hides empty time by default', () => {
  const row = {id:'r1', kind:'fact', evidence, attrs:{time:'', subject:'林澈',
    predicate:'身份', value:'领航员', modality:'asserted'}};
  assert.equal(summarizeRecord(row), '林澈的身份为“领航员”');
  assert.doesNotMatch(summarizeRecord(row), /time=|modality=/);
  assert.deepEqual(recordDeveloperFields(row), [
    ['subject','林澈'], ['predicate','身份'], ['value','领航员'],
    ['modality','asserted'],
  ]);
});

test('clarifications have a separate natural label from confirmed issues', () => {
  assert.equal(clarificationKindName('clarification'), '待作者澄清');
  assert.equal(clarificationKindName('open_question'), '原文开放问题');
  const paths = completedResultPaths('run-1');
  assert.equal(paths.issues, '/api/v1/analysis-runs/run-1/issues');
  assert.equal(paths.clarifications, '/api/v1/analysis-runs/run-1/clarifications');
  assert.notEqual(paths.issues, paths.clarifications);
});

test('completed result loading never includes graph or timeline requests', () => {
  const urls = Object.values(completedResultPaths('run-1'));
  assert.equal(urls.some(url => /\/(graph|timeline)$/.test(url)), false);
  assert.equal(visualizationPath('run-1','graph'), '/api/v1/analysis-runs/run-1/graph');
  assert.equal(visualizationPath('run-1','timeline'), '/api/v1/analysis-runs/run-1/timeline');
});

test('time and knowledge records describe bounds without internal identities or invented acquisition', () => {
  assert.equal(recordKindName('narrative_time_relation'), '时间关系');
  assert.equal(recordKindName('knowledge_constraint'), '知情约束');
  const row = {id:'constraint', kind:'knowledge_constraint', evidence,
    attrs:{character:'乔予', fact:'坐标', time:'14:00', relation:'known_by', knowledge_scope:'whole_content'}};
  assert.equal(summarizeRecord(row), '最迟到14:00，乔予对“坐标”已经知情；这不代表此时才获知');
  assert.match(summarizeRecord({...row, attrs:{...row.attrs, relation:'unknown_before'}}), /14:00之前.*尚不知情/);
  assert.match(summarizeRecord({...row, attrs:{...row.attrs, relation:'unknown_through'}}), /截至14:00.*仍不知情/);
  assert.match(summarizeRecord({...row, attrs:{...row.attrs, knowledge_scope:'channel_only'}}), /其他途径尚未核清/);
  assert.match(summarizeRecord({...row, attrs:{...row.attrs, relation:'unclear'}}), /仍需核对原文/);
  const relation = {...row, kind:'narrative_time_relation', evidence:{...evidence, text:'这两件事发生在同一天。'},
    attrs:{doc_ref:'d2', left_time:'12:00', right_time:'12:00', relation:'same_day'}};
  assert.equal(summarizeRecord(relation), '这两件事发生在同一天。');
  assert.doesNotMatch(summarizeRecord(relation), /doc_ref|same_day|d2/);
});

test('bounded narrative time scope shows its source without inventing calendar dates', () => {
  const row = {id:'scope', kind:'narrative_time_scope', evidence:{...evidence,text:'当天的交接和开门按以下顺序发生。'},
    attrs:{relation:'same_day_ordered',basis:'supported_inference',member_count:'3'}};
  assert.equal(recordKindName(row.kind), '时间范围');
  assert.equal(summarizeRecord(row), row.evidence.text);
  assert.doesNotMatch(summarizeRecord(row), /same_day|member_count|sha256|\d{4}-\d{2}-\d{2}/);
});

test('knowledge acquisition and a character claim stay different and can point only to the frozen input', () => {
  const record = {id:'knowledge', kind:'knows', evidence, attrs:{character:'乔予', fact:'北港坐标', time:'14:00'}};
  const input = {document_id:'d1', document_name:'chapter.md', document_version:2};
  assert.equal(recordKindName(record.kind), '知识获得');
  assert.equal(summarizeRecord(record), '14:00，乔予得知“北港坐标”');
  assert.equal(summarizeRecord({...record, kind:'claims_knows'}), '14:00，乔予声称知道“北港坐标”');
  for (const kind of ['knows', 'claims_knows', 'knowledge_constraint']) {
    assert.equal(knowledgeRecordSnapshotVersion({...record, kind}, input), 2);
  }
  assert.equal(knowledgeRecordSnapshotVersion(record), null);
  assert.equal(knowledgeRecordSnapshotVersion(record, {...input, document_id:'current-v3'}), null);
  assert.equal(knowledgeRecordSnapshotVersion(record, {...input, document_name:'different.md'}), null);
  assert.equal(knowledgeRecordSnapshotVersion(record, {...input, document_version:0}), null);
  assert.equal(knowledgeRecordSnapshotVersion({...record, kind: 'item'}, input), null);
});

test('record review filters only the knowledge family while preserving returned order', () => {
  const rows = [
    {id:'event', kind:'event', evidence, attrs:{}},
    {id:'knows', kind:'knows', evidence, attrs:{}},
    {id:'time', kind:'narrative_time_relation', evidence, attrs:{}},
    {id:'claim', kind:'claims_knows', evidence, attrs:{}},
    {id:'unknown', kind:'future_kind', evidence, attrs:{}},
    {id:'constraint', kind:'knowledge_constraint', evidence, attrs:{}},
  ];
  assert.deepEqual(filterRecordsForReview(rows, 'all').map(row => row.id),
    ['event', 'knows', 'time', 'claim', 'unknown', 'constraint']);
  assert.deepEqual(filterRecordsForReview(rows, 'knowledge').map(row => row.id),
    ['knows', 'claim', 'constraint']);
});

test('tentative source wording requires the exact server marker and frozen input identity', () => {
  const input = {document_id:'d1', document_name:'chapter.md', document_version:2};
  const row = {id:'tentative', kind:'tentative_fact', evidence, attrs:{predicate:'需求'},
    source_wording:{text:'不需要', document_version:2}};
  assert.deepEqual(tentativeSourceWording(row, input), {text:'不需要', documentVersion:2});
  for (const invalid of [
    {...row, kind:'fact'},
    {...row, source_wording:undefined},
    {...row, source_wording:{text:'禁止', document_version:2}},
    {...row, source_wording:{text:['不需要'], document_version:2}},
    {...row, source_wording:{text:'不需要', document_version:2, internal:'hidden'}},
    {...row, source_wording:{text:'不需要', document_version:0}},
  ]) assert.equal(tentativeSourceWording(invalid, input), null);
  assert.equal(tentativeSourceWording(row), null);
  assert.equal(tentativeSourceWording({...row, attrs:{predicate:'不需要'},
    evidence:{...evidence, text:'原文明确写着不需要。'}, source_wording:undefined}, input), null);
  assert.equal(tentativeSourceWording(row, {...input, document_id:'other'}), null);
  assert.equal(tentativeSourceWording(row, {...input, document_name:'other.md'}), null);
  assert.equal(tentativeSourceWording(row, {...input, document_version:3}), null);
});
