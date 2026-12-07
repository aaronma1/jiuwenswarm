import { useSyncExternalStore } from 'react';
import { useChatStore } from '../../stores/chatStore';
import { useSessionStore } from '../../stores/sessionStore';
import type { ExhibitResult, ExhibitView } from '../../types/message';
import { openSingleAgentPanel } from '../singleAgentPanelState';
import { openTeamPanelTab } from '../teamPanelState';
import { exhibitRefreshEvent } from './exhibitBridge';

/** Key of the exhibit tab in the right-hand panel. */
export const EXHIBIT_PANEL_TAB = 'exhibit';

/** The exhibit shown in a conversation's exhibit tab. */
export interface OpenExhibit {
  exhibitId: string;
  version?: number;
  view?: ExhibitView;
  title?: string;
}

const STORAGE_PREFIX = 'jiuwenswarm:exhibit-panel:';
const VIEWS = new Set<unknown>(['page', 'slides', 'document']);
const listeners = new Set<() => void>();
/** Per conversation; kept in sessionStorage too, so a reload reopens the same exhibit. */
const openBySession = new Map<string, OpenExhibit | null>();

function parse(raw: string | null): OpenExhibit | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Record<string, unknown> | null;
    if (!value || typeof value.exhibitId !== 'string' || !value.exhibitId) return null;
    return {
      exhibitId: value.exhibitId,
      ...(typeof value.version === 'number' && value.version > 0 ? { version: value.version } : {}),
      ...(VIEWS.has(value.view) ? { view: value.view as ExhibitView } : {}),
      ...(typeof value.title === 'string' && value.title ? { title: value.title } : {}),
    };
  } catch {
    return null;
  }
}

/** The exhibit open in a conversation's exhibit tab, or null when the tab is closed. */
export function getOpenExhibit(sessionId: string | null | undefined): OpenExhibit | null {
  const key = sessionId ?? '';
  if (!openBySession.has(key)) {
    let stored: string | null = null;
    try {
      stored = window.sessionStorage.getItem(STORAGE_PREFIX + key);
    } catch {
      // Storage may be unavailable; the tab then lives in memory only.
    }
    openBySession.set(key, parse(stored));
  }
  return openBySession.get(key) ?? null;
}

function setOpenExhibit(sessionId: string | null | undefined, exhibit: OpenExhibit | null): void {
  const key = sessionId ?? '';
  openBySession.set(key, exhibit);
  try {
    if (exhibit) window.sessionStorage.setItem(STORAGE_PREFIX + key, JSON.stringify(exhibit));
    else window.sessionStorage.removeItem(STORAGE_PREFIX + key);
  } catch {
    // Keep the in-memory state when storage is unavailable.
  }
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The exhibit open in this conversation's exhibit tab; re-renders when it changes. */
export function useOpenExhibit(sessionId: string | null | undefined): OpenExhibit | null {
  return useSyncExternalStore(subscribe, () => getOpenExhibit(sessionId));
}

/** Close the exhibit tab of a conversation. */
export function closeExhibitPanel(sessionId: string | null | undefined): void {
  setOpenExhibit(sessionId, null);
}

/** Show the exhibit in the exhibit tab of the active conversation's right-hand panel. Safe to call on every click. */
export function openExhibitInPanel(exhibit: ExhibitResult): void {
  const sessionId = useChatStore.getState().activeSessionId;
  setOpenExhibit(sessionId, {
    exhibitId: exhibit.exhibitId,
    version: exhibit.version,
    view: exhibit.view,
    title: exhibit.title,
  });
  const mode = useSessionStore.getState().runtimes[sessionId ?? '']?.mode ?? 'agent';
  if (mode === 'team' || mode === 'auto_harness') openTeamPanelTab(EXHIBIT_PANEL_TAB);
  else openSingleAgentPanel(EXHIBIT_PANEL_TAB);
  // An already open viewer of the same exhibit loads it again, so it shows a deletion or a new version.
  window.dispatchEvent(exhibitRefreshEvent(exhibit.exhibitId));
}

/** Release functions of the viewers open on each exhibit (one per visit that may hold an edit hold). */
const editVisits = new Map<string, Set<() => void>>();

/** Called by a viewer while it shows an exhibit; returns the unregister function. */
export function registerExhibitEditVisit(exhibitId: string, release: () => void): () => void {
  let visits = editVisits.get(exhibitId);
  if (!visits) {
    visits = new Set();
    editVisits.set(exhibitId, visits);
  }
  visits.add(release);
  return () => {
    const current = editVisits.get(exhibitId);
    current?.delete(release);
    if (current && !current.size) editVisits.delete(exhibitId);
  };
}

/**
 * The user sent a chat message: lift the edit hold of the exhibit open in that conversation's pane, so the
 * agent can save to it again. Its next hand edit takes the hold back.
 */
export function releaseExhibitEditsForChat(sessionId: string | null | undefined): void {
  const open = getOpenExhibit(sessionId);
  if (!open) return;
  editVisits.get(open.exhibitId)?.forEach((release) => release());
}
