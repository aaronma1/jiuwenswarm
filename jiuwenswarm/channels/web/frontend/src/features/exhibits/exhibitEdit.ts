/**
 * Pure logic of exhibit editing in the viewer: the "exhibit-edit" channel between the page's edit layer
 * (kit/edit.js) and the shell, operation checks, and stamp renumbering.
 *
 * The backend stamps each element of the stored page with data-ex-id (the ordinal of its start tag in the
 * stored source). The frame reports operations by stamp id; the shell sends them to exhibit.edit, which
 * applies them to the stored text and answers with shifts (every id >= from adds by) for the frame's live
 * stamps and for operations still waiting to be sent.
 *
 * No React, DOM or network: runs under node --test.
 */
import type { ExhibitWhere } from './exhibitBridge';

export const EXHIBIT_EDIT_CHANNEL = 'exhibit-edit';
/** The backend refuses more operations than this in one exhibit.edit call. */
export const MAX_EDIT_OPS = 50;
/** CSS properties a style operation may set; the backend holds the same list. */
export const EDIT_STYLE_PROPS: readonly string[] = [
  'translate',
  'width',
  'height',
  'font-weight',
  'font-style',
  'font-size',
  'color',
  'text-align',
  'text-decoration',
];
/**
 * "section": a heading (text) followed by a paragraph (body), for Add section; "slide": the same in a new
 * <section class="ex-slide">, for Add slide.
 */
export const INSERT_TAGS: readonly string[] = ['h2', 'h3', 'p', 'section', 'slide'];
/** Operations that change the page's structure: the shell loads the page again after them. */
const STRUCTURAL: ReadonlySet<string> = new Set(['delete', 'move', 'duplicate', 'paste', 'insert']);
const MAX_TEXT_HTML = 200_000;
const MAX_IDS = 500;

export type EditOp =
  | { op: 'style'; id: number; set: Record<string, string | null> }
  | { op: 'text'; id: number; html: string }
  | { op: 'delete'; ids: number[] }
  | { op: 'move'; id: number; before?: number; after?: number }
  | { op: 'duplicate'; ids: number[] }
  | { op: 'paste'; ids: number[]; after: number }
  | { op: 'insert'; after: number; tag: 'h2' | 'h3' | 'p' | 'section' | 'slide'; text: string; body?: string };

export type EditAction = 'undo' | 'redo' | 'heartbeat' | 'release';

export interface EditShift {
  from: number;
  by: number;
}

export interface EditRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** One selected element as the frame reports it. */
export interface EditItem {
  id: number;
  tag: string;
  text: string;
  /** Drawn by the page's own script (or a chart, diagram, canvas): not editable by hand, "Ask agent" instead. */
  drawn: boolean;
  rect: EditRect;
  where: ExhibitWhere | null;
}

/** exhibit.edit's answer to operations, undo and redo. */
export interface EditResult {
  version: number;
  rev: string;
  changed: boolean;
  shifts: EditShift[];
  new_ids: number[];
  reload: boolean;
  /** Whether the visit has a change to take back / put back. */
  can_undo: boolean;
  can_redo: boolean;
  /** Heartbeat only: false once the visit's draft became a version (another visit edited, a release, or the agent). */
  holding: boolean;
}

export type EditKey = 'undo' | 'redo' | 'copy' | 'paste';
export type FormatCommand = 'bold' | 'italic' | 'delete' | 'addSlide' | 'deleteSlide' | 'addSection';

/** A button of the edit bar. */
export type EditButton = 'undo' | 'redo' | 'addSlide' | 'deleteSlide' | 'addSection' | 'delete' | 'bold' | 'italic';

/**
 * The edit bar of a view, as groups of buttons in order: history, structure, text. Slides add and delete whole
 * slides; the page and document views add a section (heading and paragraph) and delete what is selected.
 */
export function toolbarFor(view: 'page' | 'slides' | 'document'): EditButton[][] {
  return [
    ['undo', 'redo'],
    view === 'slides' ? ['addSlide', 'deleteSlide'] : ['addSection', 'delete'],
    ['bold', 'italic'],
  ];
}

/** Notices the frame can raise, by i18n key under exhibits.edit. */
export const EDIT_NOTICES: ReadonlySet<string> = new Set(['slideNotEditable']);

export type EditDecision =
  | { kind: 'ignore' }
  | { kind: 'edit-ready' }
  /** seen: how many "applied" messages the frame had taken in when it reported (its stamp numbering). */
  | { kind: 'edit-selection'; items: EditItem[]; texting: boolean; seen: number }
  /** live: Add slide or Delete slide, which the frame does in place once saved (no reload). */
  | { kind: 'edit-ops'; ops: EditOp[]; seen: number; live: boolean }
  /** Text still being typed, not saved yet: what to save if the viewer closes first. */
  | { kind: 'edit-pending'; ops: EditOp[]; seen: number }
  /** The frame couldn't do a live change in place: load the page again. */
  | { kind: 'edit-reload' }
  | { kind: 'edit-key'; name: EditKey }
  | { kind: 'edit-notice'; key: string };

const isId = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;
const FINITE = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const EDIT_KEYS: ReadonlySet<string> = new Set(['undo', 'redo', 'copy', 'paste']);

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function readIds(value: unknown): number[] | null {
  if (!Array.isArray(value) || !value.length || value.length > MAX_IDS || !value.every(isId)) return null;
  return [...new Set(value as number[])];
}

function readWhere(value: unknown): ExhibitWhere | null {
  const where = asRecord(value);
  if (!where || (where.kind !== 'slide' && where.kind !== 'page')) return null;
  return Number.isInteger(where.n) && (where.n as number) > 0 ? { kind: where.kind, n: where.n as number } : null;
}

/** A style value: a short string without anything that could leave the declaration; null removes the property. */
function readStyleValue(value: unknown): string | null | undefined {
  if (value === null) return null;
  if (typeof value !== 'string') return undefined;
  const text = value.trim();
  if (!text || text.length > 64 || /[;{}<>\\]|url\(|expression\(/i.test(text)) return undefined;
  return text;
}

/** One operation from the frame, checked against the contract; null when it is malformed. */
export function readOp(raw: unknown): EditOp | null {
  const op = asRecord(raw);
  if (!op) return null;
  switch (op.op) {
    case 'style': {
      const set = asRecord(op.set);
      if (!isId(op.id) || !set) return null;
      const clean: Record<string, string | null> = {};
      for (const [prop, value] of Object.entries(set)) {
        if (!EDIT_STYLE_PROPS.includes(prop)) return null;
        const read = readStyleValue(value);
        if (read === undefined) return null;
        clean[prop] = read;
      }
      return Object.keys(clean).length ? { op: 'style', id: op.id, set: clean } : null;
    }
    case 'text':
      if (!isId(op.id) || typeof op.html !== 'string' || op.html.length > MAX_TEXT_HTML) return null;
      return { op: 'text', id: op.id, html: op.html };
    case 'delete':
    case 'duplicate': {
      const ids = readIds(op.ids);
      return ids ? { op: op.op, ids } : null;
    }
    case 'move': {
      if (!isId(op.id)) return null;
      const before = isId(op.before) ? op.before : undefined;
      const after = isId(op.after) ? op.after : undefined;
      if ((before === undefined) === (after === undefined)) return null;
      if (before === op.id || after === op.id) return null;
      return before !== undefined ? { op: 'move', id: op.id, before } : { op: 'move', id: op.id, after };
    }
    case 'paste': {
      const ids = readIds(op.ids);
      return ids && isId(op.after) ? { op: 'paste', ids, after: op.after } : null;
    }
    case 'insert':
      if (!isId(op.after) || typeof op.tag !== 'string' || !INSERT_TAGS.includes(op.tag)) return null;
      if (typeof op.text !== 'string' || op.text.length > 10_000) return null;
      if (op.tag === 'section' || op.tag === 'slide') {
        if (typeof op.body !== 'string' || op.body.length > 10_000) return null;
        return { op: 'insert', after: op.after, tag: op.tag, text: op.text, body: op.body };
      }
      if (op.body !== undefined) return null;
      return { op: 'insert', after: op.after, tag: op.tag as 'h2' | 'h3' | 'p', text: op.text };
    default:
      return null;
  }
}

/** The frame's operations, all checked: one malformed operation drops the whole message. */
export function readOps(raw: unknown): EditOp[] | null {
  if (!Array.isArray(raw) || !raw.length) return null;
  const ops: EditOp[] = [];
  for (const item of raw) {
    const op = readOp(item);
    if (!op) return null;
    ops.push(op);
  }
  return ops;
}

export function isStructural(op: EditOp): boolean {
  return STRUCTURAL.has(op.op);
}

/** Operations in calls of at most MAX_EDIT_OPS, each structural operation ending its call. */
export function batchOps(ops: readonly EditOp[]): EditOp[][] {
  const batches: EditOp[][] = [];
  let current: EditOp[] = [];
  for (const op of ops) {
    current.push(op);
    if (current.length >= MAX_EDIT_OPS || isStructural(op)) {
      batches.push(current);
      current = [];
    }
  }
  if (current.length) batches.push(current);
  return batches;
}

function readItem(raw: unknown): EditItem | null {
  const item = asRecord(raw);
  if (!item || !isId(item.id)) return null;
  const rect = asRecord(item.rect) ?? {};
  const num = (value: unknown) => (FINITE(value) ? value : 0);
  return {
    id: item.id,
    tag: typeof item.tag === 'string' ? item.tag.toLowerCase().slice(0, 32) : '',
    text: typeof item.text === 'string' ? item.text.slice(0, 200) : '',
    drawn: item.drawn === true,
    rect: { left: num(rect.left), top: num(rect.top), width: num(rect.width), height: num(rect.height) },
    where: readWhere(item.where),
  };
}

/** A message on the "exhibit-edit" channel from the frame. */
export function classifyEditMessage(message: Record<string, unknown>): EditDecision {
  const seen = Number.isInteger(message.seen) && (message.seen as number) >= 0 ? (message.seen as number) : 0;
  switch (message.type) {
    case 'ready':
      return { kind: 'edit-ready' };
    case 'selection': {
      if (!Array.isArray(message.items)) return { kind: 'ignore' };
      const items = message.items.map(readItem).filter((item): item is EditItem => item !== null);
      return { kind: 'edit-selection', items, texting: message.texting === true, seen };
    }
    case 'ops': {
      const ops = readOps(message.ops);
      if (!ops) return { kind: 'ignore' };
      // Only one slide inserted or one element deleted can be live; anything else reloads as before.
      const live = message.live === true && ops.length === 1
        && ((ops[0].op === 'insert' && ops[0].tag === 'slide') || (ops[0].op === 'delete' && ops[0].ids.length === 1));
      return { kind: 'edit-ops', ops, seen, live };
    }
    case 'pending': {
      // No operations: nothing is pending any more (the text was typed back to what is saved).
      if (Array.isArray(message.ops) && !message.ops.length) return { kind: 'edit-pending', ops: [], seen };
      const ops = readOps(message.ops);
      return ops && ops.every((op) => op.op === 'text') ? { kind: 'edit-pending', ops, seen } : { kind: 'ignore' };
    }
    case 'reload':
      return { kind: 'edit-reload' };
    case 'key':
      return typeof message.name === 'string' && EDIT_KEYS.has(message.name)
        ? { kind: 'edit-key', name: message.name as EditKey }
        : { kind: 'ignore' };
    case 'notice':
      return typeof message.key === 'string' && EDIT_NOTICES.has(message.key)
        ? { kind: 'edit-notice', key: message.key }
        : { kind: 'ignore' };
    default:
      return { kind: 'ignore' };
  }
}

/** A stamp id after one batch of shifts, applied in order. */
export function shiftId(id: number, shifts: readonly EditShift[]): number {
  let out = id;
  for (const shift of shifts) if (out >= shift.from) out += shift.by;
  return out;
}

export function shiftIds(ids: readonly number[], batches: readonly (readonly EditShift[])[]): number[] {
  return ids.map((id) => batches.reduce((value, shifts) => shiftId(value, shifts), id));
}

/** Operations numbered before these batches of shifts, renumbered after them. */
export function shiftOps(ops: readonly EditOp[], batches: readonly (readonly EditShift[])[]): EditOp[] {
  if (!batches.some((shifts) => shifts.length)) return [...ops];
  const one = (id: number) => shiftIds([id], batches)[0];
  return ops.map((op): EditOp => {
    switch (op.op) {
      case 'style':
      case 'text':
        return { ...op, id: one(op.id) };
      case 'delete':
      case 'duplicate':
        return { ...op, ids: shiftIds(op.ids, batches) };
      case 'move':
        return {
          op: 'move',
          id: one(op.id),
          ...(op.before !== undefined ? { before: one(op.before) } : {}),
          ...(op.after !== undefined ? { after: one(op.after) } : {}),
        };
      case 'paste':
        return { ...op, ids: shiftIds(op.ids, batches), after: one(op.after) };
      case 'insert':
        return { ...op, after: one(op.after) };
      default:
        return op;
    }
  });
}

/** exhibit.edit's answer, with defaults for anything missing. */
export function readEditResult(raw: unknown): EditResult {
  const result = asRecord(raw) ?? {};
  const shifts = Array.isArray(result.shifts)
    ? result.shifts
        .map(asRecord)
        .filter((s): s is Record<string, unknown> => s !== null && Number.isInteger(s.from) && Number.isInteger(s.by))
        .map((s) => ({ from: s.from as number, by: s.by as number }))
    : [];
  return {
    version: Number.isInteger(result.version) ? (result.version as number) : 0,
    rev: typeof result.rev === 'string' ? result.rev : '',
    changed: result.changed !== false,
    shifts,
    new_ids: Array.isArray(result.new_ids) ? result.new_ids.filter(isId) : [],
    reload: result.reload === true,
    can_undo: result.can_undo === true,
    can_redo: result.can_redo === true,
    holding: result.holding !== false,
  };
}

/** Messages the shell sends to the frame's edit layer. */
export const editCommand = {
  enable: (on: boolean, select?: readonly number[]) => ({
    channel: EXHIBIT_EDIT_CHANNEL,
    type: 'enable' as const,
    on,
    ...(select && select.length ? { select: [...select] } : {}),
  }),
  format: (cmd: FormatCommand, value?: unknown) => ({
    channel: EXHIBIT_EDIT_CHANNEL,
    type: 'format' as const,
    cmd,
    ...(value !== undefined ? { value } : {}),
  }),
  /** live: the frame does the change in place (Add slide / Delete slide) instead of being loaded again. */
  applied: (shifts: readonly EditShift[], newIds: readonly number[], live = false) => ({
    channel: EXHIBIT_EDIT_CHANNEL,
    type: 'applied' as const,
    shifts: [...shifts],
    new_ids: [...newIds],
    ...(live ? { live: true } : {}),
  }),
  select: (ids: readonly number[]) => ({ channel: EXHIBIT_EDIT_CHANNEL, type: 'select' as const, ids: [...ids] }),
};

/** The operations for pasting copied elements: after the last selected one, or after the last copied one. */
export function pasteOps(copied: readonly number[], selected: readonly number[]): EditOp[] {
  if (!copied.length) return [];
  const after = selected.length ? selected[selected.length - 1] : copied[copied.length - 1];
  return [{ op: 'paste', ids: [...copied], after }];
}

/** A new id for one visit of the viewer to an exhibit. */
export function newEditSession(random: () => number = Math.random): string {
  const cryptoApi = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    try {
      return cryptoApi.randomUUID();
    } catch {
      /* not a secure context: fall back below */
    }
  }
  const hex = (n: number) => Array.from({ length: n }, () => Math.floor(random() * 16).toString(16)).join('');
  return `${hex(8)}-${hex(4)}-4${hex(3)}-${(8 + Math.floor(random() * 4)).toString(16)}${hex(3)}-${hex(12)}`;
}
