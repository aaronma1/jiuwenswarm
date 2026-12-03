/**
 * Pure logic of the Exhibits gallery page: which exhibits get large cards, and which thumbnail
 * pictures to ask the gateway for next. Kept free of React and the DOM so it runs under node --test.
 */

/** Previews exist inside a window this many times the gallery's visible height, centred on it. */
export const PREVIEW_WINDOW = 1.5;
/** Pictures asked for at once: as many as the gateway makes at once. */
export const PICTURES_AT_ONCE = 4;
/** Of those, how many may be for thumbnails outside the window (made ahead of the scroll). */
export const PICTURES_AHEAD = 2;

export interface Span {
  top: number;
  bottom: number;
}

/** The window around the visible part of the list inside which thumbnails are loaded. */
export function previewWindow(visible: Span, factor: number = PREVIEW_WINDOW): Span {
  const pad = ((visible.bottom - visible.top) * (factor - 1)) / 2;
  return { top: visible.top - pad, bottom: visible.bottom + pad };
}

/** Cache key of one picture: the exhibit's selected version (the one last picked, else the latest) in one colour scheme. */
export function pictureKey(exhibitId: string, version: number, dark: boolean): string {
  return `${exhibitId}@${version}:${dark ? 'dark' : 'light'}`;
}

/**
 * Split the list into large cards and rows. The rows always list every exhibit. Without a search, the
 * first exhibits are also shown as cards above the list, as many as fit in one row of the card grid;
 * while searching, there are no cards.
 */
export function splitGallery<T>(items: readonly T[], columns: number, searching: boolean): { cards: T[]; rows: T[] } {
  if (searching) return { cards: [], rows: [...items] };
  const count = Math.max(1, Math.floor(columns) || 1);
  return { cards: items.slice(0, count), rows: [...items] };
}

/** Smallest card width and the gap between cards; ExhibitGallery.css lays the card grid out with the same. */
export const CARD_MIN_WIDTH = 240;
export const CARD_GAP = 16;

/** How many cards fit in one row of a card grid this wide (at least one). */
export function cardColumns(width: number, minWidth: number = CARD_MIN_WIDTH, gap: number = CARD_GAP): number {
  if (!(width > 0)) return 1;
  return Math.max(1, Math.floor((width + gap) / (minWidth + gap)));
}

export interface PictureSlot {
  key: string;
  top: number;
  bottom: number;
  /** The picture was asked for (or is in the cache). */
  asked: boolean;
  /** No picture could be made for it: it shows the live page instead. */
  failed: boolean;
}

export interface PicturePlan {
  /** Pictures to ask for now, most wanted first. */
  ask: string[];
  /** Slots inside the window that show the live page. */
  live: string[];
}

/**
 * Which pictures to ask for next. Pictures for thumbnails inside the window come first, nearest the
 * middle first, a few at a time, so the rows on screen never wait behind rows scrolled past. Once the
 * window is served, the thumbnails outside it are asked for too, fewer at a time (so a row that
 * scrolls in finds a free slot): those the scroll is heading for before those behind it, nearest
 * first. Nothing is asked ahead once a picture has failed: none can be made (no browser).
 *
 * @param heading 1 when the list last scrolled down, -1 when up.
 */
export function planPictures(
  slots: readonly PictureSlot[],
  window: Span,
  asking: number,
  heading: number,
  anyFailed: boolean,
  limits: { atOnce: number; ahead: number } = { atOnce: PICTURES_AT_ONCE, ahead: PICTURES_AHEAD },
): PicturePlan {
  const middle = (window.top + window.bottom) / 2;
  const waiting: { key: string; far: number }[] = [];
  const ahead: { key: string; far: number; behind: boolean }[] = [];
  const live: string[] = [];
  for (const slot of slots) {
    const inside = slot.bottom >= window.top && slot.top <= window.bottom;
    if (slot.failed) {
      if (inside) live.push(slot.key);
      continue;
    }
    if (slot.asked) continue;
    const off = (slot.top + slot.bottom) / 2 - middle;
    if (inside) waiting.push({ key: slot.key, far: Math.abs(off) });
    else ahead.push({ key: slot.key, far: Math.abs(off), behind: off * heading < 0 });
  }
  waiting.sort((a, b) => a.far - b.far);
  const ask = waiting.slice(0, Math.max(0, limits.atOnce - asking)).map((item) => item.key);
  if (waiting.length || anyFailed) return { ask, live };
  ahead.sort((a, b) => Number(a.behind) - Number(b.behind) || a.far - b.far);
  return { ask: ahead.slice(0, Math.max(0, limits.ahead - asking)).map((item) => item.key), live };
}

/** The list after an exhibit was pinned or unpinned: pinned first by pin order, the rest newest first. */
export function applyPin<T extends { exhibit_id: string; pinned: boolean; created_at: string }>(
  items: readonly T[],
  exhibitId: string,
  pinned: boolean,
): T[] {
  const updated = items.map((item) => (item.exhibit_id === exhibitId ? { ...item, pinned } : item));
  const pins = updated.filter((item) => item.pinned && item.exhibit_id !== exhibitId);
  const target = updated.find((item) => item.exhibit_id === exhibitId);
  if (target?.pinned) pins.push(target); // newly pinned goes last among the pins
  const rest = updated
    .filter((item) => !item.pinned)
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  return [...pins, ...rest];
}
