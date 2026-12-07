/**
 * Pure logic for the exhibit viewer shell: the data bridge and the pager relay.
 *
 * The exhibit page runs in a sandboxed srcdoc frame with an opaque origin. It talks to the shell
 * through postMessage using the page kit's existing protocol (no kit changes):
 *
 * - data bridge, channel "exhibit": the page sends { channel, reqId, op, key?, value? } and waits
 *   for { channel, reqId, ok, value? | error? };
 * - pager, channel "exhibit-pages": the page reports { current, total }; the shell sends
 *   { op: hello | prev | next | goto | key }.
 *
 * - edit layer, channel "exhibit-edit": see exhibitEdit.ts.
 *
 * Invariant: the exhibit_id of every data call comes from the shell, never from the message.
 * Kept free of React and network imports so it can be tested under node.
 */

import { classifyEditMessage, EXHIBIT_EDIT_CHANNEL, type EditDecision } from './exhibitEdit';

export const EXHIBIT_DATA_CHANNEL = 'exhibit';
export const EXHIBIT_PAGES_CHANNEL = 'exhibit-pages';

export type ExhibitDataOp = 'get' | 'set' | 'delete' | 'all' | 'clear';

const DATA_OPS: ReadonlySet<string> = new Set<ExhibitDataOp>(['get', 'set', 'delete', 'all', 'clear']);
const KEYED_OPS: ReadonlySet<string> = new Set<ExhibitDataOp>(['get', 'set', 'delete']);

export interface ExhibitDataParams {
  exhibit_id: string;
  op: ExhibitDataOp;
  key?: string;
  value?: unknown;
}

export interface FrameMessageEventLike {
  source: unknown;
  data: unknown;
}

export interface ExhibitDataReply {
  channel: typeof EXHIBIT_DATA_CHANNEL;
  reqId: string;
  ok: boolean;
  value?: unknown;
  error?: string;
}

/** Where something is in the Slides or Document view, as the page kit reports it. */
export interface ExhibitWhere {
  kind: 'slide' | 'page';
  n: number;
}

/** A chart's data as the chart kit's Edit data protocol carries it. */
export interface ChartTable {
  kind: string;
  head?: string;
  cols: string[];
  rows: { label: string; values: (number | null)[]; added?: boolean }[];
  [extra: string]: unknown;
}

export interface ChartInfo {
  key: string;
  name: string;
  table: ChartTable;
  /** The original table as JSON, for Reset and the Edited badge. */
  pristine: string | null;
  colors: string[];
}

export type ItemKind = 'chart' | 'diagram' | 'drawing' | 'callout' | 'panel' | 'code';

export interface ItemAction {
  action: 'export' | 'edit' | 'ref' | 'copy';
  item: { id: string; kind: ItemKind; key: string; name: string };
  /** The button's box in the frame's coordinates. */
  rect: { left: number; top: number; width: number; height: number };
  text?: string;
  where: ExhibitWhere | null;
}

export type ThumbSprite =
  | { urls: string[] }
  | { url: string; width: number; step: number; pages: number };

export type FrameDecision =
  | { kind: 'ignore' }
  /** Run exhibit.data with these params, then answer with dataReply / errorReply. */
  | { kind: 'data'; reqId: string; params: ExhibitDataParams }
  /** The message was ours but malformed: answer immediately. */
  | { kind: 'reply'; reply: ExhibitDataReply }
  | { kind: 'pages'; current: number; total: number }
  | { kind: 'charts'; charts: ChartInfo[] }
  | { kind: 'chart-saved'; key: string; note: string }
  | ({ kind: 'item' } & ItemAction)
  /** Text selected in the page (empty when the selection went), with where it ends in the frame. */
  | { kind: 'quote'; text: string; top: number; x: number; y: number; where: ExhibitWhere | null }
  | { kind: 'thumbs'; sprite: ThumbSprite }
  | { kind: 'snapshot'; reqId: string; url?: string; error?: string }
  | { kind: 'scroll'; y: number }
  | { kind: 'scrolled' }
  | Exclude<EditDecision, { kind: 'ignore' }>;

const IMAGE_URL = (value: unknown): value is string => typeof value === 'string' && value.startsWith('data:image/');
const FINITE = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const ITEM_KINDS: ReadonlySet<string> = new Set(['chart', 'diagram', 'drawing', 'callout', 'panel', 'code']);
const ITEM_ACTIONS: ReadonlySet<string> = new Set(['export', 'edit', 'ref', 'copy']);
const MAX_ITEM_TEXT = 200_000;

function readWhere(value: unknown): ExhibitWhere | null {
  const where = value && typeof value === 'object' ? (value as Record<string, unknown>) : null;
  if (!where || (where.kind !== 'slide' && where.kind !== 'page')) return null;
  return Number.isInteger(where.n) && (where.n as number) > 0 ? { kind: where.kind, n: where.n as number } : null;
}

function readTable(value: unknown): ChartTable | null {
  const table = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
  if (!table || typeof table.kind !== 'string' || !Array.isArray(table.cols) || !Array.isArray(table.rows)) return null;
  const rows = [];
  for (const raw of table.rows as unknown[]) {
    const row = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : null;
    if (!row || !Array.isArray(row.values)) return null;
    rows.push({
      ...row,
      label: row.label === undefined || row.label === null ? '' : String(row.label),
      values: (row.values as unknown[]).map((v) => (FINITE(v) ? v : null)),
    });
  }
  return { ...table, kind: table.kind, cols: (table.cols as unknown[]).map(String), rows } as ChartTable;
}

function readCharts(value: unknown): ChartInfo[] | null {
  if (!Array.isArray(value)) return null;
  const charts: ChartInfo[] = [];
  for (const raw of value) {
    const chart = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : null;
    const table = chart ? readTable(chart.table) : null;
    if (!chart || typeof chart.key !== 'string' || !chart.key || !table) continue;
    charts.push({
      key: chart.key,
      name: typeof chart.name === 'string' ? chart.name : '',
      table,
      pristine: typeof chart.pristine === 'string' ? chart.pristine : null,
      colors: Array.isArray(chart.colors) ? chart.colors.filter((c): c is string => typeof c === 'string') : [],
    });
  }
  return charts;
}

/** The page kit's other channels: charts, the item rail, quotes, thumbnails, snapshots and scrolling. */
function classifyKitMessage(message: Record<string, unknown>): FrameDecision {
  switch (message.channel) {
    case 'exhibit-charts': {
      const charts = readCharts(message.charts);
      return charts ? { kind: 'charts', charts } : { kind: 'ignore' };
    }
    case 'exhibit-chart-saved':
      return typeof message.key === 'string' && message.key
        ? { kind: 'chart-saved', key: message.key, note: String(message.note ?? '') }
        : { kind: 'ignore' };
    case 'exhibit-item-action': {
      const item = message.item && typeof message.item === 'object' ? (message.item as Record<string, unknown>) : null;
      if (typeof message.action !== 'string' || !ITEM_ACTIONS.has(message.action) || !item || typeof item.id !== 'string' || !item.id) {
        return { kind: 'ignore' };
      }
      const rect = message.rect && typeof message.rect === 'object' ? (message.rect as Record<string, unknown>) : {};
      const num = (v: unknown) => (FINITE(v) ? v : 0);
      return {
        kind: 'item',
        action: message.action as ItemAction['action'],
        item: {
          id: item.id,
          kind: (typeof item.kind === 'string' && ITEM_KINDS.has(item.kind) ? item.kind : 'diagram') as ItemKind,
          key: String(item.key ?? ''),
          name: String(item.name ?? '').slice(0, 200),
        },
        rect: { left: num(rect.left), top: num(rect.top), width: num(rect.width), height: num(rect.height) },
        ...(typeof message.text === 'string' ? { text: message.text.slice(0, MAX_ITEM_TEXT) } : {}),
        where: readWhere(message.where),
      };
    }
    case 'exhibit-quote':
      if (typeof message.text !== 'string') return { kind: 'ignore' };
      return {
        kind: 'quote',
        text: message.text,
        top: FINITE(message.top) ? message.top : 0,
        x: FINITE(message.x) ? message.x : 0,
        y: FINITE(message.y) ? message.y : 0,
        where: readWhere(message.where),
      };
    case 'exhibit-thumbs':
      if (Array.isArray(message.urls) && message.urls.length && message.urls.every(IMAGE_URL)) {
        return { kind: 'thumbs', sprite: { urls: message.urls as string[] } };
      }
      if (IMAGE_URL(message.url) && FINITE(message.width) && FINITE(message.step) && Number.isInteger(message.pages)) {
        return { kind: 'thumbs', sprite: { url: message.url, width: message.width, step: message.step, pages: message.pages as number } };
      }
      return { kind: 'ignore' };
    case 'exhibit-snapshot':
      if (typeof message.reqId !== 'string') return { kind: 'ignore' };
      if (IMAGE_URL(message.url)) return { kind: 'snapshot', reqId: message.reqId, url: message.url };
      if (typeof message.error === 'string') return { kind: 'snapshot', reqId: message.reqId, error: message.error };
      return { kind: 'ignore' };
    case 'exhibit-scroll':
      return FINITE(message.y) ? { kind: 'scroll', y: message.y } : { kind: 'ignore' };
    case 'exhibit-scrolled':
      return { kind: 'scrolled' };
    case EXHIBIT_EDIT_CHANNEL:
      return classifyEditMessage(message);
    default:
      return { kind: 'ignore' };
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

export function errorReply(reqId: string, error: unknown): ExhibitDataReply {
  const message =
    error instanceof Error && error.message
      ? error.message
      : typeof error === 'string' && error
        ? error
        : 'exhibit data request failed';
  return { channel: EXHIBIT_DATA_CHANNEL, reqId, ok: false, error: message };
}

/** Reads and "all" carry a value back; writes answer with a bare ok, as the page kit expects. */
export function dataReply(reqId: string, op: ExhibitDataOp, result: unknown): ExhibitDataReply {
  const base = { channel: EXHIBIT_DATA_CHANNEL, reqId, ok: true } as const;
  if (op !== 'get' && op !== 'all') return base;
  const record = asRecord(result);
  return { ...base, value: record ? record.value : undefined };
}

/**
 * Decide what to do with a window "message" event.
 *
 * Only messages whose source is this shell's own iframe window are considered; a missing frame
 * window never matches (a null source must not be accepted by a null frame).
 */
export function classifyFrameMessage(
  event: FrameMessageEventLike,
  frameWindow: unknown,
  exhibitId: string,
): FrameDecision {
  if (!frameWindow || event.source !== frameWindow) return { kind: 'ignore' };
  const message = asRecord(event.data);
  if (!message) return { kind: 'ignore' };

  if (message.channel === EXHIBIT_PAGES_CHANNEL) {
    const { current, total } = message;
    if (!Number.isInteger(current) || !Number.isInteger(total)) return { kind: 'ignore' };
    if ((current as number) < 0 || (total as number) < 0) return { kind: 'ignore' };
    return { kind: 'pages', current: current as number, total: total as number };
  }

  if (message.channel !== EXHIBIT_DATA_CHANNEL) return classifyKitMessage(message);
  if (typeof message.reqId !== 'string') return { kind: 'ignore' };
  const reqId = message.reqId;
  const op = message.op;
  if (typeof op !== 'string' || !DATA_OPS.has(op)) {
    return { kind: 'reply', reply: errorReply(reqId, 'unsupported exhibit data operation') };
  }
  const params: ExhibitDataParams = { exhibit_id: exhibitId, op: op as ExhibitDataOp };
  if (KEYED_OPS.has(op)) {
    if (typeof message.key !== 'string' || !message.key) {
      return { kind: 'reply', reply: errorReply(reqId, 'exhibit data key must be a non-empty string') };
    }
    params.key = message.key;
  }
  if (op === 'set') params.value = message.value;
  return { kind: 'data', reqId, params };
}

export type PagerCommand =
  | { channel: typeof EXHIBIT_PAGES_CHANNEL; op: 'hello' | 'prev' | 'next' }
  | { channel: typeof EXHIBIT_PAGES_CHANNEL; op: 'goto'; page: number }
  | { channel: typeof EXHIBIT_PAGES_CHANNEL; op: 'key'; key: string };

/** Keys the shell passes to a slides page, as the plugin's viewer did. */
export const PAGER_KEYS: readonly string[] = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End'];

export function pagerCommand(op: 'hello' | 'prev' | 'next'): PagerCommand;
export function pagerCommand(op: 'goto', page: number): PagerCommand;
export function pagerCommand(op: 'key', key: string): PagerCommand;
export function pagerCommand(op: 'hello' | 'prev' | 'next' | 'goto' | 'key', arg?: number | string): PagerCommand {
  if (op === 'goto') return { channel: EXHIBIT_PAGES_CHANNEL, op, page: Number(arg) };
  if (op === 'key') return { channel: EXHIBIT_PAGES_CHANNEL, op, key: String(arg) };
  return { channel: EXHIBIT_PAGES_CHANNEL, op };
}

/** Arrow keys the shell forwards to a slides page; null for anything else. */
export function slidesKeyCommand(key: string): PagerCommand | null {
  return PAGER_KEYS.includes(key) ? pagerCommand('key', key) : null;
}

/** Messages the shell sends to the page kit besides the pager and the data bridge. */
export const kitCommand = {
  chartsRequest: () => ({ channel: 'exhibit-charts-request' }),
  chartEdit: (key: string, table: ChartTable) => ({ channel: 'exhibit-chart-edit', key, table }),
  chartReset: (key: string) => ({ channel: 'exhibit-chart-reset', key }),
  railState: (editing: string | null) => ({ channel: 'exhibit-rail-state', editing }),
  snapshot: (reqId: string, item?: string) => ({ channel: 'exhibit-snapshot', reqId, ...(item ? { item } : {}) }),
  thumbsRequest: () => ({ channel: 'exhibit-thumbs-request' }),
  scrollTo: (y: number) => ({ channel: 'exhibit-scroll-to', y }),
  print: () => ({ channel: 'exhibit-print' }),
};

/** Page frames load kit libraries from an absolute URL because a srcdoc frame has no usable base. */
export function buildLibBase(apiRoot: string, origin: string): string {
  const root = apiRoot.replace(/\/+$/, '');
  return new URL(`${root}/application-plugins/exhibit/assets/lib/`, origin).href;
}

/** The backend's error code (for example exhibit_not_found), whatever shape the transport wraps it in. */
export function exhibitErrorCode(error: unknown): string {
  const record = asRecord(error);
  const direct = record?.code;
  if (typeof direct === 'string' && direct) return direct.toLowerCase();
  const payload = asRecord(record?.payload);
  const nested = payload?.code ?? asRecord(payload?.error)?.code;
  return typeof nested === 'string' ? nested.toLowerCase() : '';
}

/** Window event asking an open viewer of one exhibit to load it again (sent when its chat card is opened). */
export const EXHIBIT_REFRESH_EVENT = 'jiuwenswarm:exhibit-refresh';

export function exhibitRefreshEvent(exhibitId: string): CustomEvent<{ exhibitId: string }> {
  return new CustomEvent(EXHIBIT_REFRESH_EVENT, { detail: { exhibitId } });
}

/** Window event sent when a tool result reports a saved exhibit, so an open Exhibits page lists it. */
export const EXHIBIT_SAVED_EVENT = 'jiuwenswarm:exhibit-saved';

/** Whether a refresh event is meant for the viewer showing this exhibit. */
export function isRefreshFor(event: Event, exhibitId: string): boolean {
  return (event as CustomEvent<{ exhibitId?: unknown }>).detail?.exhibitId === exhibitId;
}
