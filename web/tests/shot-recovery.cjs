// Run: node web/tests/shot-recovery.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

const output = ts.transpileModule(fs.readFileSync(path.join(__dirname, '../lib/shot-recovery.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const context = { exports: {} };
vm.runInNewContext(output, context);
const { aggregateRecovery, summarizeRecovery } = context.exports;

const reference = [
  ['india_open_2022_final', 743, 1071],
  ['denmark_open_2022_sf', 495, 663],
  ['all_england_2022_sf', 978, 1377],
  ['all_england_2022_ws_final', 587, 796],
];
const inputs = reference.map(([id]) => ({
  id, agreement: require('../public/data/' + id + '/showcase.json').agreement,
}));
const { pooled, matches } = aggregateRecovery([...inputs, { id: 'unlabeled', agreement: null }]);
for (const [id, correct, labeled] of reference) {
  const row = matches.find(match => match.id === id).summary;
  assert.equal(row.correct, correct);
  assert.equal(row.labeled, labeled);
  assert.equal(row.recovery, correct / labeled);
}
assert.equal(matches.at(-1).summary, null);
assert.equal(pooled.recovery, 2803 / 3907);
assert.equal(pooled.shots.length, 10);
assert.equal(pooled.unmapped, 70);
assert.equal(pooled.unmappedMatched, 14);
assert.equal(pooled.missed, 449);
assert.equal(pooled.confused, 641);
assert.equal(pooled.correct + pooled.confused + pooled.unmappedMatched + pooled.missed, pooled.labeled);
for (const [i, row] of pooled.shots.entries()) {
  if (i) assert.ok(row.recovery <= pooled.shots[i - 1].recovery);
  assert.equal(row.correct + row.confused + row.missed, row.labeled);
  assert.equal(row.confusions.reduce((total, c) => total + c.n, 0), row.confused);
  assert.ok(row.confusions.every(c => c.pred !== row.shot));
}
const push = pooled.shots.find(row => row.shot === 'push');
assert.equal(push.recovery, 77 / 248);
assert.equal(push.missed, 23);
assert.equal(push.confused, 148);
assert.equal(push.confusions[0].pred, 'lift');
assert.equal(push.confusions[0].n, 85);

const sample = {
  nLabel: 9, nMatched: 4, e2e: 0.111,
  recall: [{ shot: 'push', n: 4, nLabel: 6 }, { shot: 'clear', n: 0, nLabel: 3 }],
  confusion: [
    { label: 'push', pred: 'push', n: 1 }, { label: 'push', pred: 'lift', n: 1 },
    { label: 'push', pred: 'drive', n: 1 }, { label: 'push', pred: 'drop', n: 1 },
  ],
};
const one = summarizeRecovery(sample);
assert.equal(one.recovery, 1 / 9, 'rounded e2e must not be used');
assert.equal(one.shots[0].confusions.map(c => c.pred).join(','), 'drive,drop,lift');
assert.equal(one.shots[1].missed, 3, 'a wholly missed class still appears');
assert.equal(one.shots[1].recovery, 0);
assert.equal(summarizeRecovery({ ...sample, nMatched: 0, confusion: [],
  recall: [{ shot: 'push', n: 0, nLabel: 9 }] }).recovery, 0);
assert.equal(aggregateRecovery([]).pooled, null);
assert.equal(summarizeRecovery(undefined), null);
assert.equal(summarizeRecovery({ ...sample, recall: [{ shot: 'push', n: 4 }] }), null);
assert.equal(summarizeRecovery({ ...sample, confusion: [] }), null, 'incomplete confusion data');
assert.equal(summarizeRecovery({ ...sample, nLabel: 8 }), null, 'inconsistent denominators');
assert.throws(() => aggregateRecovery([inputs[0], inputs[0]]), /unique matches/);
console.log('Shot recovery: exact counts, pooled denominators, ranked confusions, misses, and missing data passed.');
