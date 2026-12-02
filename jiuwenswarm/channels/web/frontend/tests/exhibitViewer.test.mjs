import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import {
  buildLibBase,
  classifyFrameMessage,
  dataReply,
  errorReply,
  exhibitErrorCode,
  exhibitRefreshEvent,
  isRefreshFor,
  pagerCommand,
  slidesKeyCommand,
} from '../node_modules/.cache/exhibit-viewer/features/exhibits/exhibitBridge.mjs';
import {
  normalizeToolResultPayload,
  parseExhibitResult,
} from '../node_modules/.cache/exhibit-viewer/features/tool-events/toolEventNormalizer.mjs';
import {
  HTML_PREVIEW_SANDBOX,
  previewKind,
} from '../node_modules/.cache/exhibit-viewer/components/ArtifactsPanel/filePreviewModel.mjs';

const read = (relative) => readFile(new URL(relative, import.meta.url), 'utf8');

const FRAME = { name: 'own iframe window' };
const OTHER = { name: 'some other window' };
const ID = 'ex-shell';

const dataMessage = (extra = {}) => ({ channel: 'exhibit', reqId: 'r1', op: 'get', key: 'k', ...extra });

test('bridge accepts messages only from the shell own iframe window', () => {
  assert.equal(classifyFrameMessage({ source: FRAME, data: dataMessage() }, FRAME, ID).kind, 'data');
  assert.equal(classifyFrameMessage({ source: OTHER, data: dataMessage() }, FRAME, ID).kind, 'ignore');
  assert.equal(classifyFrameMessage({ source: null, data: dataMessage() }, FRAME, ID).kind, 'ignore');
  // A missing frame window must never match a null source.
  assert.equal(classifyFrameMessage({ source: null, data: dataMessage() }, null, ID).kind, 'ignore');
  assert.equal(classifyFrameMessage({ source: undefined, data: dataMessage() }, undefined, ID).kind, 'ignore');
});

test('bridge ignores other channels and malformed envelopes', () => {
  for (const data of [
    null,
    'exhibit',
    ['exhibit'],
    { channel: 'exhibit-quote', reqId: 'r1', op: 'get', key: 'k' },
    { channel: 'exhibit-scroll', y: 'top' },
    { channel: 'exhibit-unknown', x: 1 },
    { channel: 'exhibit-snapshot', reqId: 'r1' },
    { reqId: 'r1', op: 'get', key: 'k' },
    dataMessage({ reqId: 7 }),
    dataMessage({ reqId: undefined }),
  ]) {
    assert.equal(classifyFrameMessage({ source: FRAME, data }, FRAME, ID).kind, 'ignore', JSON.stringify(data));
  }
});

test('bridge takes exhibit_id from the shell and never from the message', () => {
  const forged = dataMessage({ exhibit_id: 'victim', exhibitId: 'victim', id: 'victim' });
  const decision = classifyFrameMessage({ source: FRAME, data: forged }, FRAME, ID);
  assert.equal(decision.kind, 'data');
  assert.equal(decision.params.exhibit_id, ID);
  assert.deepEqual(Object.keys(decision.params).sort(), ['exhibit_id', 'key', 'op']);
});

test('bridge maps each data op to an exhibit.data call', () => {
  const run = (data) => classifyFrameMessage({ source: FRAME, data }, FRAME, ID);
  assert.deepEqual(run(dataMessage({ op: 'get', key: 'todo' })).params, { exhibit_id: ID, op: 'get', key: 'todo' });
  assert.deepEqual(run(dataMessage({ op: 'set', key: 'todo', value: { a: [1, 2] } })).params, {
    exhibit_id: ID,
    op: 'set',
    key: 'todo',
    value: { a: [1, 2] },
  });
  assert.deepEqual(run(dataMessage({ op: 'delete', key: 'todo' })).params, { exhibit_id: ID, op: 'delete', key: 'todo' });
  // all / clear take no key or value, even if the page sends some.
  assert.deepEqual(run(dataMessage({ op: 'all', key: 'x', value: 1 })).params, { exhibit_id: ID, op: 'all' });
  assert.deepEqual(run(dataMessage({ op: 'clear', key: 'x', value: 1 })).params, { exhibit_id: ID, op: 'clear' });
  assert.equal(run(dataMessage({ op: 'get', key: 'todo' })).reqId, 'r1');
});

test('bridge answers unsupported ops and missing keys with an error reply instead of a call', () => {
  const run = (data) => classifyFrameMessage({ source: FRAME, data }, FRAME, ID);
  for (const data of [
    dataMessage({ op: 'list' }),
    dataMessage({ op: 'update' }),
    dataMessage({ op: undefined }),
    dataMessage({ op: 'get', key: undefined }),
    dataMessage({ op: 'set', key: '' }),
    dataMessage({ op: 'delete', key: 5 }),
  ]) {
    const decision = run(data);
    assert.equal(decision.kind, 'reply', JSON.stringify(data));
    assert.equal(decision.reply.channel, 'exhibit');
    assert.equal(decision.reply.reqId, 'r1');
    assert.equal(decision.reply.ok, false);
    assert.equal(typeof decision.reply.error, 'string');
  }
});

test('bridge builds replies in the page kit protocol', () => {
  assert.deepEqual(dataReply('r1', 'get', { value: { done: true } }), {
    channel: 'exhibit',
    reqId: 'r1',
    ok: true,
    value: { done: true },
  });
  assert.deepEqual(dataReply('r2', 'all', { value: { a: 1 } }), { channel: 'exhibit', reqId: 'r2', ok: true, value: { a: 1 } });
  assert.equal(dataReply('r3', 'get', {}).value, undefined);
  for (const op of ['set', 'delete', 'clear']) {
    assert.deepEqual(dataReply('r4', op, { value: 'ignored' }), { channel: 'exhibit', reqId: 'r4', ok: true });
  }
  assert.deepEqual(errorReply('r5', new Error('data_too_large')), {
    channel: 'exhibit',
    reqId: 'r5',
    ok: false,
    error: 'data_too_large',
  });
  assert.equal(errorReply('r6', undefined).ok, false);
  assert.equal(typeof errorReply('r6', {}).error, 'string');
});

test('bridge reads exhibit-pages position reports only from the own frame', () => {
  const report = { channel: 'exhibit-pages', current: 2, total: 9 };
  assert.deepEqual(classifyFrameMessage({ source: FRAME, data: report }, FRAME, ID), { kind: 'pages', current: 2, total: 9 });
  assert.equal(classifyFrameMessage({ source: OTHER, data: report }, FRAME, ID).kind, 'ignore');
  for (const bad of [{ current: 1.5, total: 3 }, { current: '1', total: 3 }, { current: -1, total: 3 }, { current: 0 }]) {
    assert.equal(classifyFrameMessage({ source: FRAME, data: { channel: 'exhibit-pages', ...bad } }, FRAME, ID).kind, 'ignore');
  }
});

test('pager commands and forwarded keys use the page kit exhibit-pages protocol', () => {
  assert.deepEqual(pagerCommand('hello'), { channel: 'exhibit-pages', op: 'hello' });
  assert.deepEqual(pagerCommand('prev'), { channel: 'exhibit-pages', op: 'prev' });
  assert.deepEqual(pagerCommand('next'), { channel: 'exhibit-pages', op: 'next' });
  assert.deepEqual(pagerCommand('goto', 4), { channel: 'exhibit-pages', op: 'goto', page: 4 });
  assert.deepEqual(slidesKeyCommand('ArrowLeft'), { channel: 'exhibit-pages', op: 'key', key: 'ArrowLeft' });
  assert.deepEqual(slidesKeyCommand('ArrowRight'), { channel: 'exhibit-pages', op: 'key', key: 'ArrowRight' });
  assert.equal(slidesKeyCommand('Enter'), null);
});

test('lib base is an absolute http(s) URL that ends with a slash', () => {
  for (const [root, origin] of [
    ['/api', 'http://localhost:5173'],
    ['/gateway-api', 'https://app.example.com'],
    ['http://127.0.0.1:19000/api', 'http://localhost:5173'],
    ['http://127.0.0.1:19000/api/', 'http://localhost:5173'],
  ]) {
    const base = buildLibBase(root, origin);
    assert.match(base, /^https?:\/\//, base);
    assert.ok(base.endsWith('/application-plugins/exhibit/assets/lib/'), base);
    assert.ok(!base.includes('//application-plugins'), base);
  }
  assert.equal(buildLibBase('/api', 'http://localhost:5173'), 'http://localhost:5173/api/application-plugins/exhibit/assets/lib/');
});

test('error codes are read from the transport error in any wrapper shape', () => {
  assert.equal(exhibitErrorCode(Object.assign(new Error('x'), { code: 'exhibit_not_found' })), 'exhibit_not_found');
  assert.equal(exhibitErrorCode({ payload: { code: 'EXHIBIT_NOT_FOUND' } }), 'exhibit_not_found');
  assert.equal(exhibitErrorCode(new Error('plain')), '');
  assert.equal(exhibitErrorCode(null), '');
});

const block = { exhibit_id: 'ex1', version: 2, title: 'Quarterly review', view: 'slides', notes: ['slide 3 overflows'] };

test('parseExhibitResult projects a valid block and drops malformed ones', () => {
  assert.deepEqual(parseExhibitResult(block), {
    exhibitId: 'ex1',
    version: 2,
    title: 'Quarterly review',
    view: 'slides',
    notes: ['slide 3 overflows'],
  });
  assert.deepEqual(parseExhibitResult({ exhibit_id: 'ex1', version: 1, title: '', view: 'page' }), {
    exhibitId: 'ex1',
    version: 1,
    title: '',
    view: 'page',
  });
  assert.deepEqual(parseExhibitResult({ ...block, notes: ['ok', 3, '', null] }).notes, ['ok']);
  assert.equal('notes' in parseExhibitResult({ ...block, notes: 'not a list' }), false);
  for (const bad of [
    undefined,
    null,
    'ex1',
    [],
    {},
    { ...block, exhibit_id: '' },
    { ...block, exhibit_id: 7 },
    { ...block, version: '2' },
    { ...block, version: 0 },
    { ...block, version: 1.5 },
    { ...block, title: undefined },
    { ...block, view: 'poster' },
    { ...block, view: undefined },
  ]) {
    assert.equal(parseExhibitResult(bad), undefined, JSON.stringify(bad));
  }
});

test('live and history tool results both carry the exhibit block', () => {
  const live = normalizeToolResultPayload({
    tool_result: { tool_name: 'exhibit', tool_call_id: 'c1', result: 'saved', rawOutput: { result: 'saved', exhibit: block } },
  });
  const history = normalizeToolResultPayload({
    tool_name: 'exhibit',
    tool_call_id: 'c1',
    raw_output: { result: 'saved', exhibit: block },
  });
  for (const normalized of [live, history]) {
    assert.equal(normalized.exhibit?.exhibitId, 'ex1');
    assert.equal(normalized.exhibit?.version, 2);
    assert.equal(normalized.exhibit?.view, 'slides');
  }
  const malformed = normalizeToolResultPayload({
    tool_name: 'exhibit',
    tool_call_id: 'c2',
    raw_output: { result: 'saved', exhibit: { ...block, view: 'poster' } },
  });
  assert.equal('exhibit' in malformed, false);
  const none = normalizeToolResultPayload({ tool_name: 'exhibit', tool_call_id: 'c3', raw_output: { result: 'ok' } });
  assert.equal('exhibit' in none, false);
});

test('the artifacts panel knows nothing about exhibits', async () => {
  assert.equal(previewKind({ name: 'page.html', mimeType: 'text/html' }), 'html');
  for (const file of ['FilePreview.tsx', 'filePreviewModel.ts', 'ArtifactExpandedPanel.tsx', 'artifactCollection.ts']) {
    const source = await read(`../src/components/ArtifactsPanel/${file}`);
    assert.ok(!/exhibit/i.test(source), `${file} must not mention exhibits`);
  }
});

test('exhibit viewer frame uses the shared sandbox, which keeps an opaque origin', async () => {
  const tokens = HTML_PREVIEW_SANDBOX.split(/\s+/).filter(Boolean);
  assert.ok(tokens.includes('allow-scripts'));
  assert.ok(!tokens.includes('allow-same-origin'));

  const source = await read('../src/features/exhibits/ExhibitViewer.tsx');
  assert.match(source, /import \{ HTML_PREVIEW_SANDBOX \} from '..\/..\/components\/ArtifactsPanel\/filePreviewModel'/);
  assert.match(source, /sandbox=\{HTML_PREVIEW_SANDBOX\}/);
  assert.match(source, /srcDoc=\{page\.html\}/);
  assert.ok(!source.includes('allow-same-origin'), 'the viewer must not widen the sandbox');
  assert.ok(!source.includes('sandbox="'), 'the sandbox must not be redefined inline');
  assert.ok(!/const\s+\w*SANDBOX\w*\s*=/.test(source), 'the sandbox policy must not be redefined');
});

test('viewer routes frame messages through the bridge with the shell exhibit id', async () => {
  const source = await read('../src/features/exhibits/ExhibitViewer.tsx');
  assert.match(source, /classifyFrameMessage\(event, frameRef\.current\?\.contentWindow \?\? null, exhibitId\)/);
});

test('exhibits open in their own closable tab of the right-hand panel', async () => {
  const panel = await read('../src/components/ToolPanel/index.tsx');
  assert.match(panel, /key: EXHIBIT_PANEL_TAB/);
  assert.match(panel, /<ExhibitViewer/);
  assert.match(panel, /closeExhibitPanel\(resolvedSessionId\)/);
  const card = await read('../src/features/exhibits/ExhibitCard.tsx');
  assert.match(card, /from '.\/exhibitPanel'/);
  const state = await read('../src/features/exhibits/exhibitPanel.ts');
  assert.match(state, /export const EXHIBIT_PANEL_TAB = 'exhibit'/);
  assert.match(state, /openSingleAgentPanel\(EXHIBIT_PANEL_TAB\)/);
  assert.match(state, /openTeamPanelTab\(EXHIBIT_PANEL_TAB\)/);
});

test('the Exhibits page reads the list again when an exhibit is saved', async () => {
  const ws = await read('../src/hooks/useWebSocket.ts');
  assert.match(ws, /if \(toolResult\.exhibit\) window\.dispatchEvent\(new CustomEvent\(EXHIBIT_SAVED_EVENT\)\)/);
  const gallery = await read('../src/features/exhibits/ExhibitGalleryPage.tsx');
  assert.match(gallery, /window\.addEventListener\(EXHIBIT_SAVED_EVENT, bump\)/);
  assert.match(gallery, /window\.setInterval\(bump, REFRESH_INTERVAL_MS\)/);
});

test('a refresh event reaches only the viewer of the same exhibit', () => {
  const event = exhibitRefreshEvent(ID);
  assert.equal(isRefreshFor(event, ID), true);
  assert.equal(isRefreshFor(event, 'another-exhibit'), false);
  assert.equal(isRefreshFor(new Event('jiuwenswarm:exhibit-refresh'), ID), false);
});
