import assert from 'node:assert/strict';
import test from 'node:test';

import { classifyFrameMessage } from '../node_modules/.cache/exhibit-viewer/features/exhibits/exhibitBridge.mjs';
import {
  MAX_EDIT_OPS,
  batchOps,
  classifyEditMessage,
  editCommand,
  newEditSession,
  pasteOps,
  readEditResult,
  readOp,
  readOps,
  shiftId,
  shiftIds,
  shiftOps,
  toolbarFor,
} from '../node_modules/.cache/exhibit-viewer/features/exhibits/exhibitEdit.mjs';

const FRAME = { name: 'own iframe window' };
const ID = 'monthly-budget-8d02e7';
const classify = (data, source = FRAME) => classifyFrameMessage({ source, data }, FRAME, ID);
const edit = (message) => ({ channel: 'exhibit-edit', ...message });

test('edit messages reach the shell only from its own frame', () => {
  assert.deepEqual(classify(edit({ type: 'ready' })), { kind: 'edit-ready' });
  assert.deepEqual(classify(edit({ type: 'ready' }), { name: 'another window' }), { kind: 'ignore' });
  assert.deepEqual(classify(edit({ type: 'nonsense' })), { kind: 'ignore' });
});

test('a selection report is read with defaults for what is missing', () => {
  const decision = classify(edit({
    type: 'selection',
    texting: true,
    seen: 2,
    items: [
      { id: 7, tag: 'P', text: 'Rent went up', drawn: false, rect: { left: 1, top: 2, width: 3, height: 4 }, where: { kind: 'slide', n: 2 } },
      { id: 'x' },
      { id: 9, tag: 'canvas', drawn: true },
    ],
  }));
  assert.equal(decision.kind, 'edit-selection');
  assert.equal(decision.texting, true);
  assert.equal(decision.seen, 2);
  assert.deepEqual(decision.items.map((item) => item.id), [7, 9]);
  assert.equal(decision.items[0].tag, 'p');
  assert.deepEqual(decision.items[0].where, { kind: 'slide', n: 2 });
  assert.deepEqual(decision.items[1].rect, { left: 0, top: 0, width: 0, height: 0 });
  assert.equal(decision.items[1].drawn, true);
  assert.equal(decision.items[1].where, null);
  assert.equal(classify(edit({ type: 'selection', items: 'no' })).kind, 'ignore');
});

test('keys are forwarded only when known', () => {
  assert.deepEqual(classifyEditMessage({ type: 'key', name: 'undo' }), { kind: 'edit-key', name: 'undo' });
  assert.deepEqual(classifyEditMessage({ type: 'key', name: 'paste' }), { kind: 'edit-key', name: 'paste' });
  assert.deepEqual(classifyEditMessage({ type: 'key', name: 'print' }), { kind: 'ignore' });
});

test('operations follow the contract', () => {
  assert.deepEqual(readOp({ op: 'style', id: 4, set: { translate: '12px -4px', 'font-weight': null } }), {
    op: 'style', id: 4, set: { translate: '12px -4px', 'font-weight': null },
  });
  assert.equal(readOp({ op: 'style', id: 4, set: { position: 'absolute' } }), null, 'property outside the allowlist');
  assert.equal(readOp({ op: 'style', id: 4, set: { color: 'red; background: url(x)' } }), null, 'value leaving its declaration');
  assert.equal(readOp({ op: 'style', id: 4, set: {} }), null);
  assert.equal(readOp({ op: 'style', id: -1, set: { color: 'red' } }), null);
  assert.deepEqual(readOp({ op: 'text', id: 3, html: 'A <b>b</b>' }), { op: 'text', id: 3, html: 'A <b>b</b>' });
  assert.deepEqual(readOp({ op: 'delete', ids: [5, 5, 6] }), { op: 'delete', ids: [5, 6] });
  assert.equal(readOp({ op: 'delete', ids: [] }), null);
  assert.deepEqual(readOp({ op: 'move', id: 5, before: 2 }), { op: 'move', id: 5, before: 2 });
  assert.deepEqual(readOp({ op: 'move', id: 5, after: 9 }), { op: 'move', id: 5, after: 9 });
  assert.equal(readOp({ op: 'move', id: 5, before: 2, after: 9 }), null, 'one place only');
  assert.equal(readOp({ op: 'move', id: 5 }), null);
  assert.equal(readOp({ op: 'move', id: 5, after: 5 }), null);
  assert.deepEqual(readOp({ op: 'paste', ids: [3], after: 8 }), { op: 'paste', ids: [3], after: 8 });
  assert.deepEqual(readOp({ op: 'insert', after: 8, tag: 'h2', text: 'New heading' }), { op: 'insert', after: 8, tag: 'h2', text: 'New heading' });
  assert.equal(readOp({ op: 'insert', after: 8, tag: 'script', text: '' }), null);
  assert.equal(readOp({ op: 'drop-table' }), null);
  assert.equal(readOps([{ op: 'delete', ids: [1] }, { op: 'nope' }]), null, 'one bad operation drops the message');
  assert.equal(classify(edit({ type: 'ops', ops: [] })).kind, 'ignore');
  assert.deepEqual(classify(edit({ type: 'ops', ops: [{ op: 'delete', ids: [1] }], seen: 1 })), {
    kind: 'edit-ops', ops: [{ op: 'delete', ids: [1] }], seen: 1, live: false,
  });
});

test('operations are sent in calls the backend takes, a structural one ending its call', () => {
  const style = (id) => ({ op: 'style', id, set: { color: 'red' } });
  const many = Array.from({ length: MAX_EDIT_OPS + 3 }, (_, i) => style(i));
  assert.deepEqual(batchOps(many).map((batch) => batch.length), [MAX_EDIT_OPS, 3]);
  const mixed = [style(1), { op: 'delete', ids: [2] }, style(3)];
  assert.deepEqual(batchOps(mixed).map((batch) => batch.map((op) => op.op)), [['style', 'delete'], ['style']]);
});

test('stamp shifts renumber ids at or after their start, in order', () => {
  assert.equal(shiftId(4, [{ from: 5, by: 2 }]), 4);
  assert.equal(shiftId(5, [{ from: 5, by: 2 }]), 7);
  assert.equal(shiftId(9, [{ from: 5, by: -3 }, { from: 2, by: 1 }]), 7);
  assert.deepEqual(shiftIds([1, 6, 10], [[{ from: 5, by: 2 }], [{ from: 10, by: -1 }]]), [1, 8, 11]);
  const ops = [
    { op: 'style', id: 6, set: { color: 'red' } },
    { op: 'move', id: 7, before: 2 },
    { op: 'paste', ids: [6, 1], after: 9 },
    { op: 'insert', after: 6, tag: 'p', text: '' },
  ];
  assert.deepEqual(shiftOps(ops, [[{ from: 5, by: 1 }]]), [
    { op: 'style', id: 7, set: { color: 'red' } },
    { op: 'move', id: 8, before: 2 },
    { op: 'paste', ids: [7, 1], after: 10 },
    { op: 'insert', after: 7, tag: 'p', text: '' },
  ]);
  assert.deepEqual(shiftOps(ops, [[]]), ops, 'no shifts: unchanged');
});

test("exhibit.edit's answer is read with defaults", () => {
  assert.deepEqual(readEditResult({ version: 4, rev: 'abc', changed: true, shifts: [{ from: 3, by: 1 }, { from: 'x' }], new_ids: [8, -1], reload: true }), {
    version: 4, rev: 'abc', changed: true, shifts: [{ from: 3, by: 1 }], new_ids: [8], reload: true, can_undo: false, can_redo: false, holding: true,
  });
  assert.deepEqual(readEditResult({}), {
    version: 0, rev: '', changed: true, shifts: [], new_ids: [], reload: false, can_undo: false, can_redo: false, holding: true,
  });
  assert.equal(readEditResult({ holding: false }).holding, false); // a heartbeat whose draft became a version
});

test('shell commands to the frame use the exhibit-edit channel', () => {
  assert.deepEqual(editCommand.enable(true, [3]), { channel: 'exhibit-edit', type: 'enable', on: true, select: [3] });
  assert.deepEqual(editCommand.enable(false), { channel: 'exhibit-edit', type: 'enable', on: false });
  assert.deepEqual(editCommand.format('bold'), { channel: 'exhibit-edit', type: 'format', cmd: 'bold' });
  assert.deepEqual(editCommand.format('delete'), { channel: 'exhibit-edit', type: 'format', cmd: 'delete' });
  assert.deepEqual(editCommand.applied([{ from: 1, by: 2 }], [5]), { channel: 'exhibit-edit', type: 'applied', shifts: [{ from: 1, by: 2 }], new_ids: [5] });
  assert.deepEqual(editCommand.select([1, 2]), { channel: 'exhibit-edit', type: 'select', ids: [1, 2] });
});

test('paste goes after the selection, else after what was copied', () => {
  assert.deepEqual(pasteOps([3, 4], [9, 12]), [{ op: 'paste', ids: [3, 4], after: 12 }]);
  assert.deepEqual(pasteOps([3, 4], []), [{ op: 'paste', ids: [3, 4], after: 4 }]);
  assert.deepEqual(pasteOps([], [9]), []);
});

test('each visit gets its own edit session id', () => {
  const a = newEditSession();
  assert.match(a, /^[0-9a-f-]{36}$/);
  assert.notEqual(newEditSession(), a);
});

test('the edit bar depends on the view: slides add and delete slides, the others add sections and delete', () => {
  assert.deepEqual(toolbarFor('slides'), [['undo', 'redo'], ['addSlide', 'deleteSlide'], ['bold', 'italic']]);
  for (const view of ['page', 'document']) {
    assert.deepEqual(toolbarFor(view), [['undo', 'redo'], ['addSection', 'delete'], ['bold', 'italic']]);
  }
});

test('a section insert carries a body; other inserts may not', () => {
  assert.deepEqual(readOp({ op: 'insert', after: 4, tag: 'section', text: 'New slide', body: 'Text' }), {
    op: 'insert', after: 4, tag: 'section', text: 'New slide', body: 'Text',
  });
  assert.equal(readOp({ op: 'insert', after: 4, tag: 'section', text: 'New slide' }), null);
  assert.equal(readOp({ op: 'insert', after: 4, tag: 'p', text: 'x', body: 'y' }), null);
});

test('a slide insert carries a body, like a section', () => {
  assert.deepEqual(readOp({ op: 'insert', after: 4, tag: 'slide', text: 'New slide', body: 'Text' }), {
    op: 'insert', after: 4, tag: 'slide', text: 'New slide', body: 'Text',
  });
  assert.equal(readOp({ op: 'insert', after: 4, tag: 'slide', text: 'New slide' }), null);
});

test('edit results say whether undo and redo are possible', () => {
  const read = readEditResult({ version: 2, rev: 'a', changed: true, shifts: [], new_ids: [], reload: true, can_undo: true });
  assert.equal(read.can_undo, true);
  assert.equal(read.can_redo, false);
  assert.equal(readEditResult({}).can_undo, false);
});

test('the frame may raise only known notices', () => {
  assert.deepEqual(classify(edit({ type: 'notice', key: 'slideNotEditable' })), { kind: 'edit-notice', key: 'slideNotEditable' });
  assert.deepEqual(classify(edit({ type: 'notice', key: 'anything' })), { kind: 'ignore' });
});

test('the format commands are the slimmed set', () => {
  assert.deepEqual(editCommand.format('addSlide', { heading: 'H', text: 'T' }), {
    channel: 'exhibit-edit', type: 'format', cmd: 'addSlide', value: { heading: 'H', text: 'T' },
  });
});

test('Add slide and Delete slide can be done in place; other structural ops reload', () => {
  const slide = { op: 'insert', after: 5, tag: 'slide', text: 'H', body: 'T' };
  assert.equal(classifyEditMessage({ type: 'ops', ops: [slide], seen: 2, live: true }).live, true);
  assert.equal(classifyEditMessage({ type: 'ops', ops: [{ op: 'delete', ids: [5] }], live: true }).live, true);
  assert.equal(classifyEditMessage({ type: 'ops', ops: [slide] }).live, false);  // the frame didn't ask
  assert.equal(classifyEditMessage({ type: 'ops', ops: [{ op: 'delete', ids: [5, 6] }], live: true }).live, false);
  assert.equal(classifyEditMessage({ type: 'ops', ops: [{ op: 'duplicate', ids: [5] }], live: true }).live, false);
  assert.deepEqual(classifyEditMessage({ type: 'reload' }), { kind: 'edit-reload' });
  assert.equal(editCommand.applied([], [7], true).live, true);
  assert.equal('live' in editCommand.applied([], [7]), false);
});

test('text still being typed is reported as pending; only text operations count', () => {
  const text = { op: 'text', id: 7, html: 'Hello wor' };
  assert.deepEqual(classifyEditMessage({ type: 'pending', ops: [text], seen: 1 }), { kind: 'edit-pending', ops: [text], seen: 1 });
  assert.deepEqual(classifyEditMessage({ type: 'pending', ops: [{ op: 'delete', ids: [7] }] }), { kind: 'ignore' });
  // Nothing pending any more: the text was typed back to what is saved.
  assert.deepEqual(classifyEditMessage({ type: 'pending', ops: [] }), { kind: 'edit-pending', ops: [], seen: 0 });
});
