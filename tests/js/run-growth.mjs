import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRunGrowth} from '../../reactor/server/static/run-growth.js';

const update = createRunGrowth();
const frame = (t, cycle, thickness, opts = {}) => ({
  t, recipe: {state: 'running', started_at: 1000, cycle,
    cycles_total: 10, cycle_number: cycle - 0.5},
  ellipsometer: {enabled: true, connected: true, last_recv: t,
    last_index: t, last_thickness: thickness, last_thickness_unit: 'nm', ...opts},
});

assert.deepEqual(update({t: 1000, recipe: {state: 'idle'}, ellipsometer: null}),
  {thickness: '—', growth: '—', estimated: '—'});
assert.deepEqual(update(frame(1001, 1, 2)),
  {thickness: '2.00 nm', growth: '—', estimated: '—'});
update(frame(1002, 1, 2.2));
assert.deepEqual(update(frame(1003, 2, 2.5)),
  {thickness: '2.50 nm', growth: '~+0.40 nm/cycle',
    estimated: '~5.90 nm'}, 'project from current thickness over 8.5 remaining cycles');
assert.equal(update({...frame(1004, 2, 2.5), recipe: {state: 'running',
  started_at: 1000, cycle: 2, cycles_total: 10}}).estimated,
  '—', 'missing cycle progress cannot produce a final estimate');
assert.deepEqual(update({...frame(1010, 2, 2.5), ellipsometer: {
  ...frame(1003, 2, 2.5).ellipsometer}}),
  {thickness: '—', growth: '—', estimated: '—'}, 'stale point hides all readings');
assert.equal(update(frame(1605, 3, 3)).growth, '—', 'old points leave the ten minute window');
assert.equal(update({...frame(1606, 3, 3), recipe: {state: 'running',
  started_at: 1500, cycle: 3}}).growth, '—', 'new run clears prior points');
assert.equal(update({...frame(1607, 4, 3.2, {last_thickness_unit: 'A'}),
  recipe: {state: 'running', started_at: 1500, cycle: 4}}).growth,
  '—', 'unit change clears prior points');
assert.equal(update({t: 1608, recipe: {state: 'idle'}, ellipsometer: null}).growth,
  '—', 'idle clears estimate');
const html = readFileSync(new URL('../../reactor/server/static/index.html', import.meta.url), 'utf8');
const runPane = html.split('data-pane="run"')[1].split('data-pane="hardware"')[0];
assert.match(runPane, /id="rThickness"/);
assert.match(runPane, /id="rGrowth"/);
assert.match(runPane, /id="rFinalThickness"/);
console.log('PASS run thickness and recent growth guide');
