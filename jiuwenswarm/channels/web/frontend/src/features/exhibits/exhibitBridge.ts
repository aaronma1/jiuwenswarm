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
 * Invariant: the exhibit_id of every data call comes from the shell, never from the message.
 * Kept free of React and network imports so it can be tested under node.
 */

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

export type FrameDecision =
  | { kind: 'ignore' }
  /** Run exhibit.data with these params, then answer with dataReply / errorReply. */
  | { kind: 'data'; reqId: string; params: ExhibitDataParams }
  /** The message was ours but malformed: answer immediately. */
  | { kind: 'reply'; reply: ExhibitDataReply }
  | { kind: 'pages'; current: number; total: number };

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

  if (message.channel !== EXHIBIT_DATA_CHANNEL || typeof message.reqId !== 'string') return { kind: 'ignore' };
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

export const PAGER_KEYS: readonly string[] = ['ArrowLeft', 'ArrowRight'];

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

/** Whether a refresh event is meant for the viewer showing this exhibit. */
export function isRefreshFor(event: Event, exhibitId: string): boolean {
  return (event as CustomEvent<{ exhibitId?: unknown }>).detail?.exhibitId === exhibitId;
}
