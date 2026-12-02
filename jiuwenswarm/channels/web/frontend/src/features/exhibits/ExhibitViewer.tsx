import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import {
  AlertCircle,
  AtSign,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  LoaderCircle,
  MessageSquareQuote,
  MoreHorizontal,
  PencilLine,
  Table2,
  Trash2,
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
  Tabs,
  toast,
} from '../../components/ui';
import type { ExhibitView } from '../../types/message';
import {
  deleteExhibits,
  downloadExport,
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
  /** View to open first; defaults to the exhibit's saved view. A preset exhibit's view is fixed. */
  initialView?: ExhibitView;
  /** Called after the user deleted the exhibit from the viewer. */
  onDeleted?: () => void;
}

/**
 * Shell around one exhibit page: header (title, view, version, pager, Export, Edit data, mention in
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
  const [freeformView, setFreeformView] = useState<ExhibitView>(initialView ?? 'page');
  const [page, setPage] = useState<ExhibitPage | null>(null);
  const [error, setError] = useState<LoadError | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [covered, setCovered] = useState(true);
  const [pager, setPager] = useState<{ current: number; total: number } | null>(null);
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

  // A preset (slides / document) has one fixed view; a freeform page can switch.
  const isFreeform = !meta?.kind;
  const view: ExhibitView = meta?.kind ? meta.kind : freeformView;
  const title = meta?.title || t('exhibits.untitled');
  const place = placeKey(exhibitId, view);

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
        setFreeformView((current) => (initialView ? current : isExhibitView(loadedMeta.view) ? loadedMeta.view : current));
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(toLoadError(err));
      });
    return () => {
      cancelled = true;
    };
    // initialView only seeds the first render; re-running on it would refetch for no reason.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exhibitId, attempt]);

  useEffect(() => {
    if (!meta || version === undefined) return;
    let cancelled = false;
    setLoaded(false);
    setCovered(true);
    setPager(null);
    setError(null);
    setCharts([]);
    setSprite(null);
    setQuote(null);
    placeRestored.current = false;
    getExhibitPage(exhibitId, version, view, lang)
      .then((loadedPage) => {
        if (cancelled) return;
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
  }, [exhibitId, meta, version, view, attempt, lang]);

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
        default:
          break;
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [askThumbs, exhibitId, handleItemAction, place, postToFrame, restorePlace, view]);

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

  const handleViewChange = useCallback(
    (next: ExhibitView) => {
      setFreeformView(next);
      void updateExhibit(exhibitId, { view: next }).catch(() => undefined);
    },
    [exhibitId],
  );

  const handleKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLDivElement>) => {
      if (view !== 'slides' || !pager || pager.total < 1) return;
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target as HTMLElement;
      if (target.closest('input, textarea, select, [contenteditable], [role=listbox], [role=menu]')) return;
      const command = slidesKeyCommand(event.key);
      if (!command) return;
      event.preventDefault();
      sendPager(command);
    },
    [pager, sendPager, view],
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

  const viewItems = useMemo(
    () => VIEWS.map((value) => ({ value, label: t(`exhibits.view.${value}`) })),
    [t],
  );
  const versionOptions = useMemo(() => {
    const versions = meta?.versions?.length
      ? meta.versions.map((entry) => entry.version)
      : meta
        ? Array.from({ length: Math.max(meta.latest, 1) }, (_, index) => index + 1)
        : [];
    return [...versions].reverse().map((value) => ({
      value: String(value),
      label: value === meta?.latest ? t('exhibits.versionLatest', { version: value }) : t('exhibits.versionLabel', { version: value }),
    }));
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

  return (
    <div className="exhibit-viewer" data-testid="exhibit-viewer" tabIndex={-1} onKeyDown={handleKeyDown}>
      <div className="exhibit-viewer__bar">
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
        {meta && isFreeform ? (
          <Tabs items={viewItems} value={view} onChange={handleViewChange} ariaLabel={t('exhibits.viewSwitch')} wrapperTestId="exhibit-viewer-views" />
        ) : null}
        {versionOptions.length > 1 ? (
          <Select
            className="w-[124px]"
            aria-label={t('exhibits.versionSwitch')}
            options={versionOptions}
            value={String(version ?? meta?.latest ?? '')}
            onChange={(value) => setVersion(Number(value))}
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
          {quote ? (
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
