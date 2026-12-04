import assert from 'node:assert/strict';
import test from 'node:test';

import {
  applyPin,
  cardColumns,
  pictureKey,
  planPictures,
  previewWindow,
  splitGallery,
} from '../node_modules/.cache/exhibit-viewer/features/exhibits/galleryModel.mjs';

const slot = (key, top, extra = {}) => ({ key, top, bottom: top + 100, asked: false, failed: false, ...extra });
const LIMITS = { atOnce: 4, ahead: 2 };

test('the preview window is 1.5 times the visible height, centred on it', () => {
  assert.deepEqual(previewWindow({ top: 100, bottom: 500 }), { top: 0, bottom: 600 });
  assert.deepEqual(previewWindow({ top: 0, bottom: 400 }, 1), { top: 0, bottom: 400 });
});

test('pictures inside the window are asked for nearest the middle first, four at a time', () => {
  const win = { top: 0, bottom: 1000 };
  const slots = [0, 100, 200, 300, 400, 500, 600, 700, 800].map((top) => slot(`s${top}`, top));
  const plan = planPictures(slots, win, 0, 1, false, LIMITS);
  assert.deepEqual(plan.ask, ['s400', 's500', 's300', 's600']);
  assert.deepEqual(planPictures(slots, win, 3, 1, false, LIMITS).ask, ['s400']);
  assert.deepEqual(planPictures(slots, win, 4, 1, false, LIMITS).ask, []);
});

test('nothing outside the window is asked for while the window still waits', () => {
  const win = { top: 0, bottom: 500 };
  const slots = [slot('inside', 200), slot('below', 900)];
  assert.deepEqual(planPictures(slots, win, 3, 1, false, LIMITS).ask, ['inside']);
  assert.deepEqual(planPictures(slots, win, 4, 1, false, LIMITS).ask, []);
});

test('once the window is served, pictures ahead of the scroll come before those behind it, two at a time', () => {
  const win = { top: 1000, bottom: 2000 };
  const slots = [
    slot('done', 1400, { asked: true }),
    slot('above-near', 800),
    slot('below-far', 3000),
    slot('below-near', 2200),
    slot('above-far', 0),
  ];
  assert.deepEqual(planPictures(slots, win, 0, 1, false, LIMITS).ask, ['below-near', 'below-far']);
  assert.deepEqual(planPictures(slots, win, 0, -1, false, LIMITS).ask, ['above-near', 'above-far']);
  assert.deepEqual(planPictures(slots, win, 1, 1, false, LIMITS).ask, ['below-near']);
  assert.deepEqual(planPictures(slots, win, 2, 1, false, LIMITS).ask, []);
});

test('without pictures, live pages are shown inside the window only and nothing is asked ahead', () => {
  const win = { top: 0, bottom: 500 };
  const slots = [slot('failed-in', 100, { failed: true }), slot('failed-out', 900, { failed: true }), slot('out', 1200)];
  const plan = planPictures(slots, win, 0, 1, true, LIMITS);
  assert.deepEqual(plan.live, ['failed-in']);
  assert.deepEqual(plan.ask, []);
});

test('picture keys separate versions, same-prompt edits and colour schemes', () => {
  assert.notEqual(pictureKey('a-1', 1, false, 'first'), pictureKey('a-1', 2, false, 'first'));
  assert.notEqual(pictureKey('a-1', 1, false, 'first'), pictureKey('a-1', 1, true, 'first'));
  assert.notEqual(pictureKey('a-1', 1, false, 'first'), pictureKey('a-1', 1, false, 'refined'));
});

test('the list has every exhibit; the first also get cards, one row of them; a search shows only rows', () => {
  const items = ['a', 'b', 'c', 'd', 'e'];
  assert.deepEqual(splitGallery(items, 3, false), { cards: ['a', 'b', 'c'], rows: items });
  assert.deepEqual(splitGallery(items, 0, false), { cards: ['a'], rows: items });
  assert.deepEqual(splitGallery(items, 9, false), { cards: items, rows: items });
  assert.deepEqual(splitGallery(items, 3, true), { cards: [], rows: items });
});

test('card columns follow the grid: 240 px cards with 16 px gaps', () => {
  assert.equal(cardColumns(0), 1);
  assert.equal(cardColumns(239), 1);
  assert.equal(cardColumns(496), 2);
  assert.equal(cardColumns(495), 1);
  assert.equal(cardColumns(1200), 4);
});

test('pinning moves an exhibit after the other pins; unpinning puts it back by date', () => {
  const item = (id, created, pinned = false) => ({ exhibit_id: id, created_at: created, pinned });
  const list = [item('p1', '2026-01-01', true), item('new', '2026-03-01'), item('mid', '2026-02-01'), item('old', '2026-01-15')];
  const pinned = applyPin(list, 'old', true);
  assert.deepEqual(pinned.map((i) => i.exhibit_id), ['p1', 'old', 'new', 'mid']);
  assert.equal(pinned[1].pinned, true);
  const unpinned = applyPin(pinned, 'p1', false);
  assert.deepEqual(unpinned.map((i) => i.exhibit_id), ['old', 'new', 'mid', 'p1']);
  assert.equal(list[3].pinned, false, 'the old list is not changed');
});
