import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import {
  classifyFrameMessage,
  kitCommand,
  slidesKeyCommand,
} from '../node_modules/.cache/exhibit-viewer/features/exhibits/exhibitBridge.mjs';
import {
  addRow,
  chartNoteKey,
  isEdited,
  itemReferenceFor,
  moveRow,
  quoteFor,
  readNumber,
  referenceFor,
  removeRow,
  safeFileName,
  setCell,
  shares,
} from '../node_modules/.cache/exhibit-viewer/features/exhibits/viewerModel.mjs';

const FRAME = { name: 'own iframe window' };
const OTHER = { name: 'another window' };
const ID = 'monthly-budget-8d02e7';
const classify = (data, source = FRAME) => classifyFrameMessage({ source, data }, FRAME, ID);
const PNG = 'data:image/png;base64,AAAA';
const table = () => ({ kind: 'grid', cols: ['2025', '2026'], rows: [{ label: 'Rent', values: [1, 2] }, { label: 'Food', values: [3, null] }] });

test('references and quotes are what the agent recognises', () => {
  assert.equal(referenceFor(ID, 'Monthly budget'), '@exhibit(Monthly budget #8d02e7)');
  assert.equal(referenceFor(ID, 'Deck', { kind: 'slide', n: 4 }), '@exhibit(Deck #8d02e7, slide 4)');
  assert.equal(referenceFor(ID, 'Deck', { kind: 'slide', n: 0 }), '@exhibit(Deck #8d02e7)');
  assert.equal(itemReferenceFor(ID, 'Budget', 'chart', 'By "month"'), "@exhibit(Budget #8d02e7) chart \"By 'month'\"");
  assert.equal(
    quoteFor(ID, 'Monthly budget', 'Rent\t$1,500\tFixed\r\n\n  Food  '),
    '@exhibit(Monthly budget #8d02e7)\n> Rent | $1,500 | Fixed\n> Food\n',
  );
  const long = quoteFor(ID, 'B', 'x'.repeat(1200));
  assert.match(long, /> \[quote shortened: 200 more characters\]\n$/);
});

test('the bridge reads the page kit tool channels only from the own frame', () => {
  const charts = { channel: 'exhibit-charts', charts: [{ key: 'k1', name: 'Sales', table: table(), pristine: '{}', colors: ['#f00', 3] }, { key: '', table: table() }] };
  const decided = classify(charts);
  assert.equal(decided.kind, 'charts');
  assert.equal(decided.charts.length, 1);
  assert.deepEqual(decided.charts[0].colors, ['#f00']);
  assert.equal(classify(charts, OTHER).kind, 'ignore');
  assert.deepEqual(classify({ channel: 'exhibit-chart-saved', key: 'k1', note: 'Saved' }), { kind: 'chart-saved', key: 'k1', note: 'Saved' });

  const item = classify({ channel: 'exhibit-item-action', action: 'ref', rect: { left: 5, top: 'x' },
    item: { id: 'chart:sales', kind: 'chart', key: 'k1', name: 'Sales' }, where: { kind: 'page', n: 2 } });
  assert.equal(item.kind, 'item');
  assert.deepEqual(item.rect, { left: 5, top: 0, width: 0, height: 0 });
  assert.deepEqual(item.where, { kind: 'page', n: 2 });
  assert.equal(classify({ channel: 'exhibit-item-action', action: 'delete-everything', item: { id: 'x' } }).kind, 'ignore');
  assert.equal(classify({ channel: 'exhibit-item-action', action: 'copy', item: { id: 'code:1', kind: 'evil' }, text: 'abc' }).item.kind, 'diagram');

  assert.equal(classify({ channel: 'exhibit-quote', text: 'hi', x: 1, y: 2, top: 0 }).kind, 'quote');
  assert.equal(classify({ channel: 'exhibit-thumbs', urls: [PNG, PNG] }).sprite.urls.length, 2);
  assert.equal(classify({ channel: 'exhibit-thumbs', urls: ['javascript:alert(1)'] }).kind, 'ignore');
  assert.equal(classify({ channel: 'exhibit-thumbs', url: PNG, width: 240, step: 300, pages: 3 }).sprite.pages, 3);
  assert.deepEqual(classify({ channel: 'exhibit-snapshot', reqId: 'r', url: PNG }), { kind: 'snapshot', reqId: 'r', url: PNG });
  assert.equal(classify({ channel: 'exhibit-snapshot', reqId: 'r', url: 'https://evil.example/x.png' }).kind, 'ignore');
  assert.deepEqual(classify({ channel: 'exhibit-scroll', y: 120 }), { kind: 'scroll', y: 120 });
});

test('the shell speaks the page kit protocol for charts, snapshots and the rail', () => {
  assert.deepEqual(kitCommand.chartReset('k1'), { channel: 'exhibit-chart-reset', key: 'k1' });
  assert.deepEqual(kitCommand.snapshot('r1'), { channel: 'exhibit-snapshot', reqId: 'r1' });
  assert.deepEqual(kitCommand.snapshot('r1', 'chart:a'), { channel: 'exhibit-snapshot', reqId: 'r1', item: 'chart:a' });
  assert.deepEqual(kitCommand.railState(null), { channel: 'exhibit-rail-state', editing: null });
  for (const key of ['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown']) assert.equal(slidesKeyCommand(key).key, key);
});

test('Edit data changes copy the table and leave the original alone', () => {
  const original = table();
  const pristine = JSON.stringify(original);
  const edited = setCell(original, 1, 1, 9);
  assert.equal(original.rows[1].values[1], null);
  assert.equal(edited.rows[1].values[1], 9);
  assert.equal(isEdited(edited, pristine), true);
  assert.equal(isEdited(original, pristine), false);
  assert.deepEqual(moveRow(original, 0, 1).rows.map((r) => r.label), ['Food', 'Rent']);
  assert.equal(moveRow(original, 0, 5), original);
  assert.deepEqual(removeRow(original, 0).rows.map((r) => r.label), ['Food']);
  const added = addRow(original);
  assert.deepEqual(added.rows[2], { label: '', values: [null, null], added: true });
  assert.equal(addRow({ kind: 'points', cols: ['x', 'y'], rows: [{ label: 'A', values: [1, 2] }] }).rows[1].label, 'A');
  assert.deepEqual(shares({ kind: 'slices', cols: ['v'], rows: [{ label: 'a', values: [1] }, { label: 'b', values: [3] }] }), ['25.0%', '75.0%']);
});

test('typed numbers and file names', () => {
  assert.equal(readNumber(' 1,500 '), 1500);
  assert.equal(readNumber('$2.5%'), 2.5);
  assert.equal(readNumber(''), null);
  assert.equal(readNumber('abc'), null);
  assert.equal(safeFileName('Q3: plan / "draft"?', 'png'), 'Q3 plan draft.png');
  assert.equal(safeFileName('***', 'pdf'), 'exhibit.pdf');
  assert.equal(chartNoteKey('Saved'), 'exhibits.data.saved');
  assert.equal(chartNoteKey("Can't draw this: bad"), 'exhibits.data.cantDraw');
  assert.equal(chartNoteKey('something new'), null);
});

test('the viewer keeps the frame sandboxed and sends the page the app theme', async () => {
  const source = await readFile(new URL('../src/features/exhibits/ExhibitViewer.tsx', import.meta.url), 'utf8');
  assert.match(source, /colorScheme: dark \? 'dark' : 'light'/);
  assert.match(source, /getExhibitPage\(exhibitId, version, view, lang, true\)/);
});
