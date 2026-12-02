/**
 * Pure logic of the exhibit viewer's tools: references and quotes for the chat, the Edit data table,
 * file names, and the place kept per exhibit and view. No React, DOM or network: runs under node --test.
 */
import type { ChartTable, ExhibitWhere } from './exhibitBridge';

const ELLIPSIS = '…';
const DASH = '–';

/** The short code of an exhibit id: its last dash-separated part ("sales-q3-8737fc" -> "8737fc"). */
export function exhibitCode(exhibitId: string): string {
  return exhibitId.slice(exhibitId.lastIndexOf('-') + 1);
}

/**
 * A reference the agent recognises in a chat message: "@exhibit(Title #code)", with the slide or
 * page when known ("@exhibit(Deck #ab12cd, slide 4)"). It never names a version: the agent assumes
 * the latest unless the user says otherwise.
 */
export function referenceFor(exhibitId: string, title: string, where?: ExhibitWhere | null): string {
  const at = where && (where.kind === 'slide' || where.kind === 'page') && Number.isInteger(where.n) && where.n > 0
    ? `, ${where.kind} ${where.n}`
    : '';
  const name = title.replace(/[()\n\r]+/g, ' ').replace(/\s+/g, ' ').trim();
  return `@exhibit(${name} #${exhibitCode(exhibitId)}${at})`;
}

/** A reference to one chart, diagram or drawing of an exhibit. */
export function itemReferenceFor(
  exhibitId: string, title: string, kind: string, name: string, where?: ExhibitWhere | null,
): string {
  return `${referenceFor(exhibitId, title, where)} ${kind} "${name.replace(/"/g, "'")}"`;
}

export const QUOTE_LIMIT = 1000;

/**
 * A quote of selected text for a chat message: the reference, then one "> " line per line of the
 * selection (table cells joined with " | "), cut at QUOTE_LIMIT characters with a note of how much
 * was left out.
 */
export function quoteFor(exhibitId: string, title: string, text: string, where?: ExhibitWhere | null): string {
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
    .map((line) => line.replace(/\t+/g, ' | ').replace(/\s+/g, ' ').trim())
    .filter(Boolean);
  let used = 0;
  let cut = 0;
  const kept: string[] = [];
  for (const line of lines) {
    if (used >= QUOTE_LIMIT) {
      cut += line.length;
      continue;
    }
    const room = QUOTE_LIMIT - used;
    kept.push(line.length > room ? line.slice(0, room).trimEnd() + ELLIPSIS : line);
    if (line.length > room) cut += line.length - room;
    used += line.length;
  }
  const quoted = kept.map((line) => `> ${line}`);
  if (cut) quoted.push(`> [quote shortened: ${cut.toLocaleString('en-US')} more characters]`);
  return `${referenceFor(exhibitId, title, where)}\n${quoted.join('\n')}\n`;
}

/** A file name from a title: characters Windows forbids replaced, never empty. */
export function safeFileName(name: string, extension: string): string {
  const base = name.replace(/[\\/:*?"<>|\x00-\x1f]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120) || 'exhibit';
  return `${base}.${extension}`;
}

// ---------------------------------------------------------------- Edit data table

/** A number typed into a cell: spaces, thousands separators, currency and % signs ignored; null if not a number. */
export function readNumber(text: string): number | null {
  const clean = String(text).replace(/[\s,$€£¥%]/g, '');
  if (clean === '') return null;
  const n = Number(clean);
  return Number.isFinite(n) ? n : null;
}

export function cloneTable(table: ChartTable): ChartTable {
  return JSON.parse(JSON.stringify(table)) as ChartTable;
}

/** Whether the table differs from the chart's original data. */
export function isEdited(table: ChartTable, pristine: string | null): boolean {
  if (!pristine) return false;
  try {
    return JSON.stringify(table) !== JSON.stringify(JSON.parse(pristine));
  } catch {
    return false;
  }
}

export function setCell(table: ChartTable, row: number, col: number, value: number | null): ChartTable {
  const next = cloneTable(table);
  if (next.rows[row] && col >= 0 && col < next.rows[row].values.length) next.rows[row].values[col] = value;
  return next;
}

export function setLabel(table: ChartTable, row: number, label: string): ChartTable {
  const next = cloneTable(table);
  if (next.rows[row]) next.rows[row].label = label;
  return next;
}

/**
 * A new empty row at the end. Points and values charts repeat the last row's label (the series it
 * belongs to); other kinds start with an empty label the user types.
 */
export function addRow(table: ChartTable): ChartTable {
  const next = cloneTable(table);
  const prev = next.rows[next.rows.length - 1];
  const repeat = (next.kind === 'points' || next.kind === 'values') && prev;
  next.rows.push({ label: repeat ? prev.label : '', values: next.cols.map(() => null), added: true });
  return next;
}

export function removeRow(table: ChartTable, row: number): ChartTable {
  const next = cloneTable(table);
  next.rows.splice(row, 1);
  return next;
}

/** Move a row; out-of-range moves leave the table as it is. */
export function moveRow(table: ChartTable, from: number, to: number): ChartTable {
  if (from === to || from < 0 || to < 0 || from >= table.rows.length || to >= table.rows.length) return table;
  const next = cloneTable(table);
  const [moved] = next.rows.splice(from, 1);
  next.rows.splice(to, 0, moved);
  return next;
}

/** Each slice's share of the total, as "12.5%" (a dash when the total is 0). */
export function shares(table: ChartTable): string[] {
  const total = table.rows.reduce((sum, row) => sum + (Number(row.values[0]) || 0), 0);
  return table.rows.map((row) => (total ? `${(((Number(row.values[0]) || 0) / total) * 100).toFixed(1)}%` : DASH));
}

// ---------------------------------------------------------------- place per view

/** Where the user was in an exhibit's view (scroll offset or slide index), kept in this browser. */
export function placeKey(exhibitId: string, view: string): string {
  return `exhibit-place:${exhibitId}:${view}`;
}

/** The chart kit's notes after an edit, as i18n keys; unknown notes are shown as they are. */
export function chartNoteKey(note: string): string | null {
  if (note === 'Saved') return 'exhibits.data.saved';
  if (note === 'Original data restored') return 'exhibits.data.restored';
  if (note === "Changes show here but can't be saved") return 'exhibits.data.notSaved';
  if (note.startsWith("Can't draw this")) return 'exhibits.data.cantDraw';
  return null;
}
