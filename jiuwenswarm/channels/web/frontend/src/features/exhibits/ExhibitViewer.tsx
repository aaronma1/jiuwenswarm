import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import {
  AlertCircle,
  AtSign,
  Bold,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  Italic,
  LoaderCircle,
  MessageSquareQuote,
  MoreHorizontal,
  PencilLine,
  Plus,
  Redo2,
  Table2,
  Trash2,
  Undo2,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { HTML_PREVIEW_SANDBOX } from '../../components/ArtifactsPanel/filePreviewModel';
import {
  Button,
  Dialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Select,
  toast,
} from '../../components/ui';
import type { ExhibitView } from '../../types/message';
import {
  deleteExhibits,
  downloadExport,
  editExhibit,
  downloadFile,
  exhibitData,
  exportExhibit,
  getExhibit,
  getExhibitPage,
  updateExhibit,
  type ExhibitExportFormat,
  type ExhibitMeta,
  type ExhibitPage,
} from './exhibitApi';
import {
  classifyFrameMessage,
  dataReply,
  errorReply,
  EXHIBIT_REFRESH_EVENT,
  exhibitErrorCode,
  isRefreshFor,
  kitCommand,
  pagerCommand,
  slidesKeyCommand,
  type ChartInfo,
  type ChartTable,
  type ExhibitWhere,
  type ItemAction,
  type PagerCommand,
  type ThumbSprite,
} from './exhibitBridge';
import { sendToChat } from './exhibitChat';
import {
  batchOps,
  editCommand,
  newEditSession,
  toolbarFor,
  pasteOps,
  shiftIds,
  shiftOps,
  type EditButton,
  type EditItem,
  type EditOp,
  type EditResult,
  type EditShift,
  type FormatCommand,
} from './exhibitEdit';
import { registerExhibitEditVisit } from './exhibitPanel';
import { ExhibitDataPanel } from './ExhibitDataPanel';
import { ExhibitThumbs } from './ExhibitThumbs';
import { useDarkMode } from './useDarkMode';
import { itemReferenceFor, placeKey, quoteFor, referenceFor, safeFileName } from './viewerModel';
import './ExhibitViewer.css';

const VIEWS: readonly ExhibitView[] = ['page', 'slides', 'document'];
/** Older browsers and pages that never report: the cover goes after this long anyway. */
const COVER_TIMEOUT_MS = 10_000;
/** One toast for an export: "Making…" is replaced by the result. */
const EXPORT_TOAST = 'exhibit-export';
/** While a visit holds the edit hold, it says so this often (the backend drops a hold silent for 90 s). */
const HEARTBEAT_MS = 30_000;
/** unsaved: text is being typed; it is saved when the text loses the focus, or when the viewer closes. */
type SaveState = 'idle' | 'unsaved' | 'saving' | 'saved' | 'failed';
/** A call to exhibit.edit waiting its turn; ops are numbered after the first `numbered` shift batches. */
type EditTask = { ops: EditOp[]; numbered: number; load: number; live?: boolean } | { action: 'undo' | 'redo'; load: number };

function isExhibitView(value: unknown): value is ExhibitView {
  return typeof value === 'string' && (VIEWS as readonly string[]).includes(value);
}

type LoadError = { notFound: boolean; message: string };

function toLoadError(error: unknown): LoadError {
  return {
    notFound: exhibitErrorCode(error) === 'exhibit_not_found',
    message: error instanceof Error ? error.message : String(error),
  };
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function loadPlace(key: string): number {
  try {
    return Number(localStorage.getItem(key)) || 0;
  } catch {
    return 0;
  }
}

function savePlace(key: string, value: number): void {
  try {
    localStorage.setItem(key, String(Math.round(value)));
  } catch {
    /* storage blocked: the place just isn't kept */
  }
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export interface ExhibitViewerProps {
  exhibitId: string;
  /** Version to open first; defaults to the latest. */
  version?: number;
  /** The exhibit's view as the chat card knows it, used until its record loads (then the record's fixed view). */
  initialView?: ExhibitView;
  /** Called after the user deleted the exhibit from the viewer. */
  onDeleted?: () => void;
}

/**
 * Shell around one exhibit page: header (title, version, pager, Export, Edit data, mention in
 * chat), the page thumbnails, the sandboxed frame, the Edit data panel and the Quote button.
 *
 * The page runs in a srcdoc iframe with the shared HTML preview sandbox (scripts, no same-origin).
 * It reaches saved data and the shell's tools only through the postMessage bridge in exhibitBridge.ts,
 * always scoped to the exhibitId held here.
 */
export function ExhibitViewer({ exhibitId, version: requestedVersion, initialView, onDeleted }: ExhibitViewerProps) {
  const { t, i18n } = useTranslation();
  const dark = useDarkMode();
  const lang = (i18n.resolvedLanguage ?? i18n.language ?? 'en').toLowerCase().startsWith('zh') ? 'zh' : 'en';
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const [meta, setMeta] = useState<ExhibitMeta | null>(null);
  const [version, setVersion] = useState<number | undefined>(requestedVersion);
  /** The exhibit's selected version as stored: the viewer updates it when it shows another. */
  const selectedVersion = useRef<number | undefined>(undefined);
  const [page, setPage] = useState<ExhibitPage | null>(null);
  const [error, setError] = useState<LoadError | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [covered, setCovered] = useState(true);
  const [pager, setPager] = useState<{ current: number; total: number } | null>(null);
  const [frameKey, setFrameKey] = useState(0);
  const [pageBox, setPageBox] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [charts, setCharts] = useState<ChartInfo[]>([]);
  const [dataKey, setDataKey] = useState<string | null>(null);
  const [dataOpen, setDataOpen] = useState(false);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [sprite, setSprite] = useState<ThumbSprite | null>(null);
  const [quote, setQuote] = useState<{ text: string; left: number; top: number; where: ExhibitWhere | null } | null>(null);
  const [itemMenu, setItemMenu] = useState<(ItemAction & { open: boolean }) | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editingTitle, setEditingTitle] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const snapshots = useRef(new Map<string, (result: { url?: string; error?: string }) => void>());
  const placeRestored = useRef(false);
  const thumbTimer = useRef(0);
  // Hand edits (always on): what the page reports selected, the save state, and this visit's edit session.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const editSession = useMemo(() => newEditSession(), [exhibitId]);
  const [editSel, setEditSel] = useState<{ items: EditItem[]; texting: boolean; seen: number }>({ items: [], texting: false, seen: 0 });
  const [saveState, setSaveState] = useState<SaveState>('idle');
  /** What the visit can take back / put back, as the last edit result said. */
  const [history, setHistory] = useState({ canUndo: false, canRedo: false });
  /** Set by Delete slide: the next saved edit shows "Slide deleted" with Undo. */
  const announceRef = useRef<'slideDeleted' | null>(null);
  /** The edit queue, for callbacks made before it (the Undo button of a toast). */
  const enqueueRef = useRef<(task: EditTask) => void>(() => undefined);
  const [reloadTick, setReloadTick] = useState(0);
  /** The stored text's revision of the version shown, sent with edits. */
  const revRef = useRef<string | undefined>(undefined);
  /** Text the frame is still typing, not saved yet: saved when the viewer closes first. */
  const pendingTextRef = useRef<{ ops: EditOp[]; seen: number } | null>(null);
  const exhibitIdRef = useRef(exhibitId);
  exhibitIdRef.current = exhibitId;
  const versionRef = useRef<number | undefined>(requestedVersion);
  /**
   * Whether edits apply to an older version the user chose to open (a new latest version is built from it). Otherwise
   * edits go to the latest version, and a page the agent replaced meanwhile is refused as stale instead of being
   * silently built over.
   */
  const editOlderRef = useRef(false);
  /** This visit has edited since it last released the hold (heartbeats keep the hold while true). */
  const heldRef = useRef(false);
  /** Shift batches the frame was sent since the page loaded, in order (the frame counts them as "seen"). */
  const shiftLog = useRef<EditShift[][]>([]);
  const loadRef = useRef(0);
  /** Operations aren't taken while the page is loading again (they were made on a page that is going away). */
  const blockedRef = useRef(true);
  const chainRef = useRef<Promise<void>>(Promise.resolve());
  const clipboardRef = useRef<number[]>([]);
  const pendingSelect = useRef<number[]>([]);
  /** A version made by the edit just saved: already shown live, so switching to it doesn't load the page. */
  const skipLoadFor = useRef<number | null>(null);

  // Page, slides and document are separate formats: an exhibit is only ever shown in its own, which the server
  // sends as meta.view. isFreeform: one page the viewer lays out (as opposed to an old preset's own pages).
  const isFreeform = !meta?.kind;
  const view: ExhibitView = meta?.kind ? meta.kind : isExhibitView(meta?.view) ? meta.view : (initialView ?? 'page');
  const title = meta?.title || t('exhibits.untitled');
  const place = placeKey(exhibitId, view);
  const metaReady = meta !== null;

  useEffect(() => {
    versionRef.current = version;
  }, [version]);

  useEffect(() => {
    let cancelled = false;
    setMeta(null);
    setPage(null);
    setError(null);
    setLoaded(false);
    setPager(null);
    getExhibit(exhibitId)
      .then((loadedMeta) => {
        if (cancelled) return;
        setMeta(loadedMeta);
        selectedVersion.current = loadedMeta.selected ?? loadedMeta.latest;
        setVersion((current) => current ?? selectedVersion.current);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(toLoadError(err));
      });
    return () => {
      cancelled = true;
    };
  }, [exhibitId, attempt]);

  useEffect(() => {
    if (!metaReady || version === undefined) return;
    if (skipLoadFor.current === version) {
      skipLoadFor.current = null;
      return;
    }
    let cancelled = false;
    loadRef.current += 1;
    blockedRef.current = true;
    shiftLog.current = [];
    setEditSel({ items: [], texting: false, seen: 0 });
    setLoaded(false);
    setCovered(true);
    setPager(null);
    setError(null);
    setCharts([]);
    setSprite(null);
    setQuote(null);
    placeRestored.current = false;
    getExhibitPage(exhibitId, version, view, lang, true)
      .then((loadedPage) => {
        if (cancelled) return;
        revRef.current = loadedPage.rev;
        // A new frame for every load: the same HTML again (Undo, or going back to the version the frame was opened
        // on) would otherwise not reload a frame whose page was changed live, which then never reports back.
        setFrameKey((value) => value + 1);
        setPage(loadedPage);
        // The version shown is the one the exhibit opens in next time, and the one the gallery pictures.
        if (loadedPage.version !== selectedVersion.current) {
          selectedVersion.current = loadedPage.version;
          void updateExhibit(exhibitId, { selected: loadedPage.version }).catch(() => undefined);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(toLoadError(err));
      });
    return () => {
      cancelled = true;
    };
  }, [exhibitId, metaReady, version, view, attempt, lang, reloadTick]);

  useEffect(() => {
    if (!covered) return undefined;
    const timer = window.setTimeout(() => setCovered(false), COVER_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [covered, page]);

  useEffect(() => {
    // Opening the card again reloads the exhibit, so an open viewer shows a deletion or a new version.
    const onRefresh = (event: Event) => {
      if (isRefreshFor(event, exhibitId)) setAttempt((value) => value + 1);
    };
    window.addEventListener(EXHIBIT_REFRESH_EVENT, onRefresh);
    return () => window.removeEventListener(EXHIBIT_REFRESH_EVENT, onRefresh);
  }, [exhibitId]);

  const postToFrame = useCallback((message: unknown) => {
    // The frame has an opaque origin, so "*" is the only usable target origin.
    frameRef.current?.contentWindow?.postMessage(message, '*');
  }, []);

  const askThumbs = useCallback(
    (delay: number) => {
      window.clearTimeout(thumbTimer.current);
      thumbTimer.current = window.setTimeout(() => postToFrame(kitCommand.thumbsRequest()), delay);
    },
    [postToFrame],
  );

  // Where the user was in this view: put back once the page is laid out, then kept as it changes.
  const restorePlace = useCallback(() => {
    if (placeRestored.current) return;
    placeRestored.current = true;
    const saved = loadPlace(place);
    if (saved) postToFrame(view === 'slides' ? pagerCommand('goto', saved) : kitCommand.scrollTo(saved));
  }, [place, postToFrame, view]);

  const sendToAgent = useCallback(
    (text: string) => {
      const where = sendToChat(text);
      toast.open({ content: where === 'appended' ? t('exhibits.chat.added') : t('exhibits.chat.newChat'), variant: 'success' });
    },
    [t],
  );


  // ---------------------------------------------------------------- hand edits
  // Opened on a specific older version (a card from an earlier turn): edits build a new latest version from it.
  const metaLoaded = meta !== null;
  useEffect(() => {
    if (!meta) return;
    editOlderRef.current = versionRef.current !== undefined && versionRef.current !== meta.latest;
    // Only on the first load of each exhibit: later reloads of the meta must not turn a stale page into an older one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exhibitId, metaLoaded]);

  const refreshMeta = useCallback(() => {
    getExhibit(exhibitId)
      .then((loadedMeta) => setMeta(loadedMeta))
      .catch(() => undefined);
  }, [exhibitId]);

  /** Load the page again (after a structural edit, undo or redo, or a refused edit), keeping the place. */
  const reloadPage = useCallback((target?: number) => {
    blockedRef.current = true;
    skipLoadFor.current = null;
    if (target) setVersion(target);
    setReloadTick((value) => value + 1);
  }, []);

  const runTask = useCallback(
    async (task: EditTask) => {
      if (task.load !== loadRef.current) return;
      setSaveState('saving');
      let result: EditResult;
      try {
        result =
          'action' in task
            ? await editExhibit({ exhibitId, editSession, action: task.action })
            : await editExhibit({
                exhibitId,
                editSession,
                baseRev: revRef.current,
                fromVersion: editOlderRef.current ? versionRef.current : undefined,
                ops: shiftOps(task.ops, shiftLog.current.slice(task.numbered)),
              });
      } catch (err) {
        const code = exhibitErrorCode(err);
        if (code === 'nothing_to_undo' || code === 'nothing_to_redo') {
          setSaveState(heldRef.current ? 'saved' : 'idle');
          blockedRef.current = false;
          toast.open({ content: t(code === 'nothing_to_undo' ? 'exhibits.edit.nothingToUndo' : 'exhibits.edit.nothingToRedo') });
          return;
        }
        setSaveState('failed');
        toast.open(
          code === 'stale'
            ? { content: t('exhibits.edit.stale'), variant: 'warning' }
            : { content: t('exhibits.edit.saveFailed', { error: errorText(err) }), variant: 'error' },
        );
        // The page may show a change that wasn't saved: show what is stored.
        if (code === 'stale') {
          // Someone else (the agent) saved a newer page: show the latest one and the new version list.
          editOlderRef.current = false;
          versionRef.current = undefined;
          setVersion(undefined);
          setAttempt((value) => value + 1); // reads the meta again and opens its latest version

        } else {
          reloadPage(versionRef.current);
        }
        return;
      }
      heldRef.current = true;
      editOlderRef.current = false; // the result is the latest version
      setHistory({ canUndo: result.can_undo, canRedo: result.can_redo });
      if (announceRef.current === 'slideDeleted' && !('action' in task)) {
        toast.open({
          content: t('exhibits.edit.slideDeleted'),
          actions: [{ label: t('exhibits.edit.undoShort'), onClick: () => {
            blockedRef.current = true;
            enqueueRef.current({ action: 'undo', load: loadRef.current });
          } }],
          duration: 6,
        });
      }
      announceRef.current = null;
      if (result.rev) revRef.current = result.rev;
      clipboardRef.current = shiftIds(clipboardRef.current, [result.shifts]);
      const newVersion = result.version && result.version !== versionRef.current ? result.version : null;
      if (newVersion) {
        versionRef.current = newVersion;
        refreshMeta();
      }
      // Add slide / Delete slide (live): the frame does the change in place, so the page isn't loaded again.
      const live = 'live' in task && task.live === true && result.changed && task.load === loadRef.current;
      if ((result.reload && !live) || task.load !== loadRef.current) {
        pendingSelect.current = result.new_ids;
        reloadPage(versionRef.current);
      } else {
        shiftLog.current.push(result.shifts);
        postToFrame(editCommand.applied(result.shifts, result.new_ids, live));
        if (live) blockedRef.current = false;
        if (newVersion) {
          skipLoadFor.current = newVersion;
          setVersion(newVersion);
        }
        if (view !== 'page') askThumbs(800);
      }
      setSaveState('saved');
    },
    [askThumbs, editSession, exhibitId, postToFrame, refreshMeta, reloadPage, t, view],
  );

  const enqueue = useCallback(
    (task: EditTask) => {
      chainRef.current = chainRef.current.then(() => runTask(task)).catch(() => undefined);
    },
    [runTask],
  );
  enqueueRef.current = enqueue;

  /** Operations as the frame numbered them (after `seen` shift batches). Structural ones reload the page. */
  const queueOps = useCallback(
    (ops: EditOp[], seen: number, live = false) => {
      if (blockedRef.current) return;
      for (const batch of batchOps(ops)) {
        enqueue({ ops: batch, numbered: seen, load: loadRef.current, live });
        if (batch.some((op) => op.op !== 'style' && op.op !== 'text')) {
          blockedRef.current = true;
          break;
        }
      }
    },
    [enqueue],
  );

  const undoRedo = useCallback(
    (action: 'undo' | 'redo') => {
      if (action === 'undo' ? !history.canUndo : !history.canRedo) return;
      blockedRef.current = true;
      enqueue({ action, load: loadRef.current });
    },
    [enqueue, history],
  );

  const selectedIds = useCallback(
    () => shiftIds(editSel.items.map((item) => item.id), shiftLog.current.slice(editSel.seen)),
    [editSel],
  );

  const handleEditKey = useCallback(
    (name: 'undo' | 'redo' | 'copy' | 'paste') => {
      if (name === 'undo' || name === 'redo') {
        undoRedo(name);
      } else if (name === 'copy') {
        const ids = selectedIds();
        if (!ids.length) return;
        clipboardRef.current = ids;
        toast.open({ content: t('exhibits.edit.copied'), variant: 'success' });
      } else {
        const ops = pasteOps(clipboardRef.current, selectedIds());
        if (ops.length) queueOps(ops, shiftLog.current.length);
      }
    },
    [queueOps, selectedIds, t, undoRedo],
  );

  const format = useCallback(
    (cmd: FormatCommand, value?: unknown) => postToFrame(editCommand.format(cmd, value)),
    [postToFrame],
  );

  /** Add slide / Delete slide / Add section: the frame works out what they touch (it knows the current slide). */
  const structure = useCallback(
    (cmd: 'addSlide' | 'deleteSlide' | 'addSection') => {
      if (cmd === 'addSlide') {
        // The new slide comes right after the current one: open the page there once it has loaded again.
        savePlace(place, (pager?.current ?? 0) + 1);
        format(cmd, { heading: t('exhibits.edit.newSlideTitle'), text: t('exhibits.edit.newSlideText') });
      } else if (cmd === 'addSection') {
        format(cmd, { heading: t('exhibits.edit.newSectionTitle'), text: t('exhibits.edit.newSectionText') });
      } else {
        announceRef.current = 'slideDeleted';
        format(cmd);
      }
    },
    [format, pager, place, t],
  );

  const askAgentAbout = useCallback(
    (item: EditItem) => {
      sendToAgent(itemReferenceFor(exhibitId, title, t('exhibits.edit.part'), item.text || item.tag, item.where));
    },
    [exhibitId, sendToAgent, t, title],
  );

  // One visit: heartbeats keep the hold while it has edits; closing the viewer or switching exhibit releases
  // it, and so does sending a chat message (exhibitPanel.releaseExhibitEditsForChat).
  useEffect(() => {
    heldRef.current = false;
    setHistory({ canUndo: false, canRedo: false });
    setSaveState('idle');
    clipboardRef.current = [];
    const release = () => {
      if (!heldRef.current) return;
      heldRef.current = false;
      void editExhibit({ exhibitId, editSession, action: 'release' }).catch(() => undefined);
    };
    const unregister = registerExhibitEditVisit(exhibitId, release);
    const timer = window.setInterval(() => {
      if (!heldRef.current) return;
      void editExhibit({ exhibitId, editSession, action: 'heartbeat' })
        .then((result) => {
          if (result.holding || !heldRef.current) return;
          // This visit's edits became a version (another tab edited, or the agent saved them after a long pause):
          // its undo history is gone and the page may have changed, so show the exhibit as it is now.
          heldRef.current = false;
          setHistory({ canUndo: false, canRedo: false });
          setSaveState('idle');
          toast.open({ content: t('exhibits.edit.takenOver'), variant: 'warning' });
          setAttempt((value) => value + 1);
        })
        .catch(() => undefined);
    }, HEARTBEAT_MS);
    return () => {
      window.clearInterval(timer);
      unregister();
      // Text still being typed is saved, after any save already on its way, and only then is the hold released:
      // a release that overtook a save would leave that save holding the exhibit.
      const pending = pendingTextRef.current;
      pendingTextRef.current = null;
      const rev = revRef.current;
      chainRef.current = chainRef.current
        .then(async () => {
          if (!pending) return;
          await editExhibit({
            exhibitId,
            editSession,
            // The latest rev of this exhibit: a save still on its way updates it, unless another exhibit opened.
            baseRev: exhibitIdRef.current === exhibitId ? revRef.current : rev,
            ops: shiftOps(pending.ops, shiftLog.current.slice(pending.seen)),
          });
          heldRef.current = true;
        })
        .catch(() => undefined)
        .then(release);
    };
  }, [editSession, exhibitId, t]);

  const snapshot = useCallback(
    (item?: string) =>
      new Promise<{ url?: string; error?: string }>((resolve) => {
        const reqId = `png${Date.now()}${Math.random().toString(36).slice(2, 6)}`;
        const timer = window.setTimeout(() => {
          snapshots.current.delete(reqId);
          resolve({ error: 'timeout' });
        }, 60_000);
        snapshots.current.set(reqId, (result) => {
          window.clearTimeout(timer);
          resolve(result);
        });
        postToFrame(kitCommand.snapshot(reqId, item));
      }),
    [postToFrame],
  );

  const exportPng = useCallback(
    async (item?: { id: string; name: string }) => {
      const name = item ? `${title} - ${item.name}` : title;
      toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.making', { format: 'PNG' }) });
      const result = await snapshot(item?.id);
      if (!result.url) {
        toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.failed', { error: result.error ?? '' }), variant: 'error' });
        return;
      }
      downloadFile(safeFileName(name, 'png'), result.url);
      toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.done', { name }), variant: 'success' });
    },
    [snapshot, t, title],
  );

  const exportFile = useCallback(
    async (format: Exclude<ExhibitExportFormat, 'png'>, item?: { id: string; name: string }) => {
      if (busy) return;
      setBusy(true);
      toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.making', { format: format === 'md-zip' ? 'ZIP' : format.toUpperCase() }) });
      try {
        const file = await exportExhibit({
          exhibitId,
          format,
          version,
          view: isFreeform && view !== 'page' ? view : undefined,
          item: item?.id,
          itemName: item?.name,
        });
        downloadExport(file);
        toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.done', { name: file.file_name }), variant: 'success' });
      } catch (err) {
        if (format === 'pdf' && !item && exhibitErrorCode(err) === 'no_browser') {
          // No browser on this machine to print it: the page's own print dialog, where "Save as PDF" works.
          postToFrame(kitCommand.print());
          toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.printDialog'), variant: 'warning' });
        } else {
          toast.open({ id: EXPORT_TOAST, content: t('exhibits.export.failed', { error: errorText(err) }), variant: 'error' });
        }
      } finally {
        setBusy(false);
      }
    },
    [busy, exhibitId, isFreeform, postToFrame, t, version, view],
  );

  const handleItemAction = useCallback(
    (action: ItemAction) => {
      const { item } = action;
      if (action.action === 'copy') {
        if (!action.text) return;
        void copyText(action.text).then((ok) => {
          toast.open({ content: ok ? t('exhibits.item.copied') : t('exhibits.item.copyFailed'), variant: ok ? 'success' : 'error' });
        });
      } else if (action.action === 'edit') {
        if (dataOpen && dataKey === item.key) {
          setDataOpen(false);
        } else {
          setDataKey(item.key);
          setDataOpen(true);
        }
      } else if (action.action === 'ref') {
        const kind = t(`exhibits.item.kind.${item.kind}`);
        sendToAgent(itemReferenceFor(exhibitId, title, kind, item.name, action.where));
      } else if (action.action === 'export') {
        setItemMenu({ ...action, open: true });
      }
    },
    [dataKey, dataOpen, exhibitId, sendToAgent, t, title],
  );

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const decision = classifyFrameMessage(event, frameRef.current?.contentWindow ?? null, exhibitId);
      switch (decision.kind) {
        case 'pages':
          setPager({ current: decision.current, total: decision.total });
          if (view === 'slides' && placeRestored.current) savePlace(place, decision.current);
          if (view !== 'page' && !placeRestored.current) {
            restorePlace();
            window.setTimeout(() => setCovered(false), view === 'document' ? 250 : 0);
          }
          break;
        case 'reply':
          postToFrame(decision.reply);
          break;
        case 'data': {
          const { reqId, params } = decision;
          exhibitData(params)
            .then((result) => postToFrame(dataReply(reqId, params.op, result)))
            .catch((err: unknown) => postToFrame(errorReply(reqId, err)));
          break;
        }
        case 'charts':
          setCharts(decision.charts);
          if (!decision.charts.length) setDataOpen(false);
          break;
        case 'chart-saved':
          setNotes((current) => ({ ...current, [decision.key]: decision.note }));
          if (view !== 'page') askThumbs(800);
          break;
        case 'item':
          handleItemAction(decision);
          break;
        case 'quote': {
          const frame = frameRef.current;
          if (!decision.text.trim() || !frame || decision.y <= 0 || decision.top >= frame.clientHeight) {
            setQuote(null);
            break;
          }
          setQuote({ text: decision.text, left: decision.x, top: decision.y, where: decision.where });
          break;
        }
        case 'thumbs':
          setSprite(decision.sprite);
          break;
        case 'snapshot': {
          const done = snapshots.current.get(decision.reqId);
          if (done) {
            snapshots.current.delete(decision.reqId);
            done({ url: decision.url, error: decision.error });
          }
          break;
        }
        case 'scroll':
          if (view !== 'slides' && placeRestored.current) savePlace(place, decision.y);
          break;
        case 'edit-ready':
          blockedRef.current = false;
          postToFrame(editCommand.enable(true, pendingSelect.current));
          pendingSelect.current = [];
          break;
        case 'edit-selection':
          setEditSel({ items: decision.items, texting: decision.texting, seen: decision.seen });
          break;
        case 'edit-pending':
          pendingTextRef.current = decision.ops.length ? { ops: decision.ops, seen: decision.seen } : null;
          setSaveState((state) => {
            if (state === 'saving') return state; // a save on its way says how it went
            if (decision.ops.length) return 'unsaved';
            return state === 'unsaved' ? (heldRef.current ? 'saved' : 'idle') : state;
          });
          break;
        case 'edit-ops':
          pendingTextRef.current = null;
          queueOps(decision.ops, decision.seen, decision.live);
          break;
        case 'edit-reload':
          reloadPage(versionRef.current);
          break;
        case 'edit-key':
          handleEditKey(decision.name);
          break;
        case 'edit-notice':
          announceRef.current = null;
          toast.open({ content: t(`exhibits.edit.${decision.key}`), variant: 'warning' });
          break;
        default:
          break;
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [askThumbs, exhibitId, handleEditKey, handleItemAction, place, postToFrame, queueOps, reloadPage, restorePlace, t, view]);

  // The page's item rail shows which chart Edit data is open on.
  useEffect(() => {
    if (loaded) postToFrame(kitCommand.railState(dataOpen ? dataKey : null));
  }, [dataKey, dataOpen, loaded, postToFrame]);

  // Thumbnails: asked for once the page is laid out, and again when its pages change.
  useEffect(() => {
    if (loaded && view !== 'page' && pager && pager.total > 0) askThumbs(sprite ? 400 : 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded, view, pager?.total]);

  useEffect(() => {
    if (pager) setPageBox(String(pager.current + 1));
  }, [pager]);

  const sendPager = useCallback((command: PagerCommand) => postToFrame(command), [postToFrame]);

  const handleLoad = useCallback(() => {
    setLoaded(true);
    postToFrame(pagerCommand('hello'));
    postToFrame(kitCommand.chartsRequest());
    if (view === 'page') {
      restorePlace();
      setCovered(false);
    }
  }, [postToFrame, restorePlace, view]);

  const handleKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement;
      const inField = target.closest('input, textarea, select, [contenteditable], [role=listbox], [role=menu]');
      const key = event.key.toLowerCase();
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !inField && (key === 'z' || key === 'y')) {
        event.preventDefault();
        undoRedo(key === 'y' || event.shiftKey ? 'redo' : 'undo');
        return;
      }
      if (view !== 'slides' || !pager || pager.total < 1 || editSel.items.length) return;
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      if (inField) return;
      const command = slidesKeyCommand(event.key);
      if (!command) return;
      event.preventDefault();
      sendPager(command);
    },
    [editSel.items.length, pager, sendPager, undoRedo, view],
  );

  const saveTitle = useCallback(() => {
    const wanted = (editingTitle ?? '').trim().replace(/\s+/g, ' ');
    setEditingTitle(null);
    if (!wanted || !meta || wanted === meta.title) return;
    updateExhibit(exhibitId, { title: wanted })
      .then((updated) => setMeta((current) => (current ? { ...current, title: updated.title } : current)))
      .catch((err: unknown) => toast.open({ content: t('exhibits.renameFailed', { error: errorText(err) }), variant: 'error' }));
  }, [editingTitle, exhibitId, meta, t]);

  const doDelete = useCallback(() => {
    setBusy(true);
    deleteExhibits([exhibitId])
      .then(() => {
        setConfirmDelete(false);
        toast.open({ content: t('exhibits.deleted', { title }), variant: 'success' });
        if (onDeleted) onDeleted();
        else setError({ notFound: true, message: '' });
      })
      .catch(() => {
        toast.open({ content: t('exhibits.gallery.actionFailed'), variant: 'error' });
      })
      .finally(() => setBusy(false));
  }, [exhibitId, onDeleted, t, title]);

  const versionOptions = useMemo(() => {
    const versions = meta?.versions?.length
      ? meta.versions.map((entry) => entry.version)
      : meta
        ? Array.from({ length: Math.max(meta.latest, 1) }, (_, index) => index + 1)
        : [];
    const edited = new Set((meta?.versions ?? []).filter((entry) => entry.edited_by_user).map((entry) => entry.version));
    return [...versions].reverse().map((value) => {
      const label = value === meta?.latest ? t('exhibits.versionLatest', { version: value }) : t('exhibits.versionLabel', { version: value });
      return { value: String(value), label: edited.has(value) ? t('exhibits.edit.versionEdited', { label }) : label };
    });
  }, [meta, t]);

  const exports = page?.exports ?? ['html', 'png'];
  const exportLabel = (format: ExhibitExportFormat) =>
    format === 'pdf' && isFreeform && view !== 'page' ? t(`exhibits.export.pdf_${view}`) : t(`exhibits.export.${format.replace('-', '_')}`);
  const runExport = (format: ExhibitExportFormat) => (format === 'png' ? void exportPng() : void exportFile(format));

  if (error) {
    return (
      <div
        className="flex h-full min-h-[160px] w-full flex-col items-center justify-center gap-3 p-6 text-center text-sm text-text-muted"
        data-testid="exhibit-viewer-error"
        role="alert"
      >
        <AlertCircle size={20} aria-hidden="true" />
        <div>{error.notFound ? t('exhibits.notFound') : t('exhibits.loadFailed')}</div>
        {!error.notFound && error.message ? <div className="max-w-full break-words text-xs">{error.message}</div> : null}
        {!error.notFound ? (
          <Button size="sm" onClick={() => setAttempt((value) => value + 1)}>
            {t('exhibits.retry')}
          </Button>
        ) : null}
      </div>
    );
  }

  const showPager = view !== 'page' && pager !== null && pager.total >= 1;
  const showThumbs = isFreeform && showPager && (view === 'slides' || view === 'document');
  const chartsInHeader = charts.length > 0 && !page?.items;
  const hasSelection = editSel.items.length > 0;
  // The bar stays in place (no jumping); what can't be used right now is greyed out.
  const editBar = metaReady && !error;
  const drawnItem = editSel.items.find((item) => item.drawn) ?? null;
  const canFormat = hasSelection || editSel.texting;
  const editButtons: Record<EditButton, { label: string; title: string; icon: ReactNode; letter?: boolean; disabled: boolean; run: () => void }> = {
    undo: { label: t('exhibits.edit.undoShort'), title: t('exhibits.edit.undo'), icon: <Undo2 size={15} aria-hidden="true" />, disabled: !history.canUndo, run: () => undoRedo('undo') },
    redo: { label: t('exhibits.edit.redoShort'), title: t('exhibits.edit.redo'), icon: <Redo2 size={15} aria-hidden="true" />, disabled: !history.canRedo, run: () => undoRedo('redo') },
    addSlide: { label: t('exhibits.edit.addSlide'), title: t('exhibits.edit.addSlideHint'), icon: <Plus size={15} aria-hidden="true" />, disabled: !loaded, run: () => structure('addSlide') },
    deleteSlide: { label: t('exhibits.edit.deleteSlide'), title: t('exhibits.edit.deleteSlideHint'), icon: <Trash2 size={15} aria-hidden="true" />, disabled: !loaded || !pager || pager.total < 1, run: () => structure('deleteSlide') },
    addSection: { label: t('exhibits.edit.addSection'), title: t('exhibits.edit.addSectionHint'), icon: <Plus size={15} aria-hidden="true" />, disabled: !loaded, run: () => structure('addSection') },
    delete: { label: t('exhibits.edit.deleteShort'), title: t('exhibits.edit.delete'), icon: <Trash2 size={15} aria-hidden="true" />, disabled: !hasSelection, run: () => format('delete') },
    bold: { label: t('exhibits.edit.bold'), title: t('exhibits.edit.boldHint'), icon: <Bold size={15} strokeWidth={2.6} aria-hidden="true" />, letter: true, disabled: !canFormat, run: () => format('bold') },
    italic: { label: t('exhibits.edit.italic'), title: t('exhibits.edit.italicHint'), icon: <Italic size={15} aria-hidden="true" />, letter: true, disabled: !canFormat, run: () => format('italic') },
  };
  const olderVersion = meta !== null && version !== undefined && version !== meta.latest;

  return (
    <div className="exhibit-viewer" data-testid="exhibit-viewer" tabIndex={-1} onKeyDown={handleKeyDown}>
      <div className={`exhibit-viewer__bar${editBar ? ' has-edit' : ''}`}>
        {editingTitle !== null ? (
          <input
            className="exhibit-viewer__title-input"
            value={editingTitle}
            maxLength={120}
            aria-label={t('exhibits.gallery.titleLabel')}
            autoFocus
            onChange={(event) => setEditingTitle(event.target.value)}
            onBlur={saveTitle}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.currentTarget.blur();
              if (event.key === 'Escape') setEditingTitle(null);
            }}
          />
        ) : (
          <button
            type="button"
            className="exhibit-viewer__title"
            title={t('exhibits.renameHint')}
            onClick={() => meta && setEditingTitle(meta.title)}
            data-testid="exhibit-viewer-title"
          >
            {title}
          </button>
        )}
        {editBar ? (
          <>
            <div
              className="exhibit-viewer__editbar"
              role="toolbar"
              aria-label={t('exhibits.edit.toolbar')}
              data-testid="exhibit-viewer-editbar"
              // Buttons here keep the focus in the page, so words highlighted while typing stay highlighted.
              onMouseDown={(event) => event.preventDefault()}
            >
              {toolbarFor(view).map((group, index) => (
                <span key={group.join('-')} className="exhibit-viewer__editgroup">
                  {index > 0 ? <span className="exhibit-viewer__sep" aria-hidden="true" /> : null}
                  {group.map((name) => {
                    const button = editButtons[name];
                    return (
                      <button
                        key={name}
                        type="button"
                        className={`exhibit-viewer__editbtn${button.letter ? ' is-letter' : ''}`}
                        title={button.title}
                        aria-label={button.label}
                        disabled={button.disabled}
                        onClick={button.run}
                        data-testid={`exhibit-edit-${name}`}
                      >
                        {button.icon}
                        {button.letter ? null : <span>{button.label}</span>}
                      </button>
                    );
                  })}
                </span>
              ))}
            </div>
            <span
              className="exhibit-viewer__editend"
              // Like the edit bar: clicking here keeps the focus (and the words highlighted) in the page.
              onMouseDown={(event) => event.preventDefault()}
            >
              {drawnItem ? (
                <Button
                  size="sm"
                  variant="quiet"
                  icon={<MessageSquareQuote size={14} aria-hidden="true" />}
                  title={t('exhibits.edit.drawnHint')}
                  aria-label={t('exhibits.edit.askAgent')}
                  onClick={() => askAgentAbout(drawnItem)}
                  data-testid="exhibit-viewer-ask-agent"
                >
                  <span className="exhibit-viewer__asklabel">{t('exhibits.edit.askAgent')}</span>
                </Button>
              ) : null}
              {saveState !== 'idle' ? (
                <span
                  className={`exhibit-viewer__save${saveState === 'failed' ? ' is-failed' : ''}`}
                  title={
                    saveState === 'saved' ? t('exhibits.edit.holdHint') : saveState === 'unsaved' ? t('exhibits.edit.unsavedHint') : undefined
                  }
                  role="status"
                  data-testid="exhibit-viewer-save"
                >
                  {saveState === 'saving' ? <LoaderCircle size={13} className="animate-spin" aria-hidden="true" /> : null}
                  {t(`exhibits.edit.${saveState}`)}
                </span>
              ) : null}
            </span>
          </>
        ) : null}
        {versionOptions.length > 1 ? (
          <Select
            className="min-w-[124px] max-w-[240px]"
            aria-label={t('exhibits.versionSwitch')}
            options={versionOptions}
            value={String(version ?? meta?.latest ?? '')}
            onChange={(value) => {
              const picked = Number(value);
              editOlderRef.current = meta !== null && picked !== meta.latest;
              setVersion(picked);
            }}
          />
        ) : versionOptions.length === 1 ? (
          <span className="text-xs text-text-meta">{t('exhibits.versionLabel', { version: meta?.latest ?? 1 })}</span>
        ) : null}
        {showPager ? (
          <div className="exhibit-viewer__pager" data-testid="exhibit-viewer-pager">
            <Button
              size="sm"
              variant="quiet"
              icon={<ChevronLeft size={16} aria-hidden="true" />}
              aria-label={view === 'slides' ? t('exhibits.prevSlide') : t('exhibits.prevPage')}
              disabled={pager.current <= 0}
              onClick={() => sendPager(pagerCommand('prev'))}
            />
            <input
              className="exhibit-viewer__page-input"
              inputMode="numeric"
              value={pageBox}
              style={{ width: `${String(pager.total).length + 1.6}ch` }}
              aria-label={view === 'slides' ? t('exhibits.goToSlide') : t('exhibits.goToPage')}
              title={t('exhibits.goToHint')}
              onFocus={(event) => event.currentTarget.select()}
              onChange={(event) => setPageBox(event.target.value)}
              onBlur={() => setPageBox(String(pager.current + 1))}
              onKeyDown={(event) => {
                if (event.key === 'Escape') event.currentTarget.blur();
                if (event.key !== 'Enter') return;
                event.preventDefault();
                const n = Number.parseInt(pageBox, 10);
                if (Number.isInteger(n)) sendPager(pagerCommand('goto', Math.max(1, Math.min(pager.total, n)) - 1));
                event.currentTarget.blur();
              }}
              data-testid="exhibit-viewer-position"
            />
            <span className="exhibit-viewer__of">/ {pager.total}</span>
            <Button
              size="sm"
              variant="quiet"
              icon={<ChevronRight size={16} aria-hidden="true" />}
              aria-label={view === 'slides' ? t('exhibits.nextSlide') : t('exhibits.nextPage')}
              disabled={pager.current >= pager.total - 1}
              onClick={() => sendPager(pagerCommand('next'))}
            />
          </div>
        ) : null}
        <span className="exhibit-viewer__tools">
          {chartsInHeader ? (
            <Button
              size="sm"
              variant={dataOpen ? 'secondary' : 'quiet'}
              icon={<Table2 size={16} aria-hidden="true" />}
              aria-pressed={dataOpen}
              onClick={() => setDataOpen((open) => !open)}
              data-testid="exhibit-viewer-edit-data"
            >
              {t('exhibits.data.button')}
            </Button>
          ) : null}
          <DropdownMenu open={exportOpen} onOpenChange={setExportOpen}>
            <DropdownMenuTrigger
              className="exhibit-viewer__icon"
              aria-label={t('exhibits.export.button')}
              title={t('exhibits.export.button')}
              data-testid="exhibit-viewer-export"
            >
              {busy ? <LoaderCircle size={16} className="animate-spin" aria-hidden="true" /> : <Download size={16} aria-hidden="true" />}
            </DropdownMenuTrigger>
            <DropdownMenuContent side="bottom" align="end">
              {exports.map((format) => (
                <DropdownMenuItem key={format} disabled={busy} onSelect={() => runExport(format)} testId={`exhibit-export-${format}`}>
                  {exportLabel(format)}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          <button
            type="button"
            className="exhibit-viewer__icon"
            aria-label={t('exhibits.mention')}
            title={t('exhibits.mentionHint')}
            onClick={() => sendToAgent(`${referenceFor(exhibitId, title)} `)}
            data-testid="exhibit-viewer-mention"
          >
            <AtSign size={16} aria-hidden="true" />
          </button>
          <DropdownMenu open={moreOpen} onOpenChange={setMoreOpen}>
            <DropdownMenuTrigger className="exhibit-viewer__icon" aria-label={t('exhibits.gallery.moreActions')} title={t('exhibits.gallery.moreActions')}>
              <MoreHorizontal size={16} aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent side="bottom" align="end">
              <DropdownMenuItem icon={<PencilLine size={15} />} onSelect={() => meta && setEditingTitle(meta.title)}>
                {t('exhibits.gallery.rename')}
              </DropdownMenuItem>
              <DropdownMenuItem
                icon={<Copy size={15} />}
                onSelect={() => {
                  void copyText(referenceFor(exhibitId, title)).then((ok) =>
                    toast.open({ content: ok ? t('exhibits.referenceCopied') : t('exhibits.item.copyFailed'), variant: ok ? 'success' : 'error' }),
                  );
                }}
              >
                {t('exhibits.copyReference')}
              </DropdownMenuItem>
              <DropdownMenuItem icon={<Trash2 size={15} />} danger onSelect={() => setConfirmDelete(true)}>
                {t('exhibits.gallery.delete')}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </span>
      </div>
      {olderVersion ? (
        <div className="exhibit-viewer__hint" data-testid="exhibit-viewer-older-hint">
          {t('exhibits.edit.olderHint', { latest: meta?.latest ?? 0 })}
        </div>
      ) : null}
      <div ref={bodyRef} className="exhibit-viewer__body">
        {showThumbs ? (
          <ExhibitThumbs
            view={view as 'slides' | 'document'}
            total={pager.total}
            current={pager.current}
            sprite={sprite}
            onGo={(index) => sendPager(pagerCommand('goto', index))}
          />
        ) : null}
        <div className="exhibit-viewer__stage">
          {page ? (
            <iframe
              key={frameKey}
              ref={frameRef}
              title={meta?.title || t('exhibits.frameTitle')}
              srcDoc={page.html}
              sandbox={HTML_PREVIEW_SANDBOX}
              onLoad={handleLoad}
              className="exhibit-viewer__frame"
              style={{ colorScheme: dark ? 'dark' : 'light' }}
              data-testid="exhibit-viewer-frame"
            />
          ) : null}
          {covered ? (
            <div className="exhibit-viewer__cover" data-testid="exhibit-viewer-loading">
              <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />
              {t('exhibits.loading')}
            </div>
          ) : null}
          {quote && !editSel.items.length && !editSel.texting ? (
            <button
              type="button"
              className="exhibit-viewer__quote"
              style={{ left: Math.max(8, quote.left - 60), top: quote.top + 8 }}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => {
                sendToAgent(quoteFor(exhibitId, title, quote.text, quote.where));
                setQuote(null);
              }}
              data-testid="exhibit-viewer-quote"
            >
              <MessageSquareQuote size={14} aria-hidden="true" />
              {t('exhibits.quote')}
            </button>
          ) : null}
          {itemMenu ? (
            <DropdownMenu open={itemMenu.open} onOpenChange={(open) => setItemMenu(open ? { ...itemMenu, open } : null)}>
              <DropdownMenuTrigger asChild>
                <span
                  className="exhibit-viewer__anchor"
                  style={{
                    left: itemMenu.rect.left,
                    top: itemMenu.rect.top,
                    width: Math.max(1, itemMenu.rect.width),
                    height: Math.max(1, itemMenu.rect.height),
                  }}
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent side="left" align="start">
                <DropdownMenuItem onSelect={() => void exportPng({ id: itemMenu.item.id, name: itemMenu.item.name })}>
                  {t('exhibits.export.png')}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void exportFile('pdf', { id: itemMenu.item.id, name: itemMenu.item.name })}>
                  {t('exhibits.export.pdf')}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void exportFile('html', { id: itemMenu.item.id, name: itemMenu.item.name })}>
                  {t('exhibits.export.html')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
        {dataOpen && charts.length ? (
          <ExhibitDataPanel
            charts={charts}
            chartKey={dataKey}
            notes={notes}
            onSelect={setDataKey}
            onEdit={(key: string, table: ChartTable) => postToFrame(kitCommand.chartEdit(key, table))}
            onReset={(key: string) => postToFrame(kitCommand.chartReset(key))}
            onClose={() => setDataOpen(false)}
          />
        ) : null}
      </div>
      <Dialog open={confirmDelete} titleId="exhibit-viewer-delete-title" className="exhibit-dialog" closeDisabled={busy} onCancel={() => setConfirmDelete(false)}>
        <div data-testid="exhibit-viewer-delete">
          <h2 id="exhibit-viewer-delete-title">{t('exhibits.gallery.deleteTitle')}</h2>
          <p>{t('exhibits.gallery.deleteWarning', { title })}</p>
          <footer>
            <Button type="button" disabled={busy} onClick={() => setConfirmDelete(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="button" variant="danger" disabled={busy} onClick={doDelete}>
              {t('exhibits.gallery.delete')}
            </Button>
          </footer>
        </div>
      </Dialog>
    </div>
  );
}
