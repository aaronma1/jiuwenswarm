import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { AlertCircle, ChevronLeft, ChevronRight, LoaderCircle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { HTML_PREVIEW_SANDBOX } from '../../components/ArtifactsPanel/filePreviewModel';
import { Button, Select, Tabs } from '../../components/ui';
import type { ExhibitView } from '../../types/message';
import {
  exhibitData,
  getExhibit,
  getExhibitPage,
  updateExhibit,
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
  pagerCommand,
  slidesKeyCommand,
  type PagerCommand,
} from './exhibitBridge';

const VIEWS: readonly ExhibitView[] = ['page', 'slides', 'document'];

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

export interface ExhibitViewerProps {
  exhibitId: string;
  /** Version to open first; defaults to the latest. */
  version?: number;
  /** View to open first; defaults to the exhibit's saved view. A preset exhibit's view is fixed. */
  initialView?: ExhibitView;
}

/**
 * Shell around one exhibit page: header (title, version, view), pager and the sandboxed frame.
 *
 * The page runs in a srcdoc iframe with the shared HTML preview sandbox (scripts, no same-origin).
 * It reaches saved data only through the postMessage bridge in exhibitBridge.ts, always scoped to
 * the exhibitId held here.
 */
export function ExhibitViewer({ exhibitId, version: requestedVersion, initialView }: ExhibitViewerProps) {
  const { t } = useTranslation();
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const [meta, setMeta] = useState<ExhibitMeta | null>(null);
  const [version, setVersion] = useState<number | undefined>(requestedVersion);
  const [freeformView, setFreeformView] = useState<ExhibitView>(initialView ?? 'page');
  const [page, setPage] = useState<ExhibitPage | null>(null);
  const [error, setError] = useState<LoadError | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [pager, setPager] = useState<{ current: number; total: number } | null>(null);
  const [attempt, setAttempt] = useState(0);

  // A preset (slides / document) has one fixed view; a freeform page can switch.
  const isFreeform = !meta?.kind;
  const view: ExhibitView = meta?.kind ? meta.kind : freeformView;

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
        setVersion((current) => current ?? loadedMeta.latest);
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
    setPager(null);
    setError(null);
    getExhibitPage(exhibitId, version, view)
      .then((loadedPage) => {
        if (!cancelled) setPage(loadedPage);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(toLoadError(err));
      });
    return () => {
      cancelled = true;
    };
  }, [exhibitId, meta, version, view, attempt]);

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

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const decision = classifyFrameMessage(event, frameRef.current?.contentWindow ?? null, exhibitId);
      if (decision.kind === 'pages') {
        setPager({ current: decision.current, total: decision.total });
      } else if (decision.kind === 'reply') {
        postToFrame(decision.reply);
      } else if (decision.kind === 'data') {
        const { reqId, params } = decision;
        exhibitData(params)
          .then((result) => postToFrame(dataReply(reqId, params.op, result)))
          .catch((err: unknown) => postToFrame(errorReply(reqId, err)));
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [exhibitId, postToFrame]);

  const sendPager = useCallback((command: PagerCommand) => postToFrame(command), [postToFrame]);

  const handleLoad = useCallback(() => {
    setLoaded(true);
    postToFrame(pagerCommand('hello'));
  }, [postToFrame]);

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
      if (target.closest('input, textarea, select, [contenteditable], [role=listbox]')) return;
      const command = slidesKeyCommand(event.key);
      if (!command) return;
      event.preventDefault();
      sendPager(command);
    },
    [pager, sendPager, view],
  );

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
    return versions.map((value) => ({ value: String(value), label: t('exhibits.versionLabel', { version: value }) }));
  }, [meta, t]);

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

  return (
    <div
      className="flex h-full min-h-0 w-full flex-col overflow-hidden outline-none"
      data-testid="exhibit-viewer"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
    >
      <div className="flex min-h-[40px] shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border px-3 py-1">
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-text" data-testid="exhibit-viewer-title">
          {meta?.title || t('exhibits.untitled')}
        </span>
        {meta && isFreeform ? (
          <Tabs
            items={viewItems}
            value={view}
            onChange={handleViewChange}
            ariaLabel={t('exhibits.viewSwitch')}
            wrapperTestId="exhibit-viewer-views"
          />
        ) : null}
        {versionOptions.length > 1 ? (
          <Select
            className="w-[96px]"
            aria-label={t('exhibits.versionSwitch')}
            options={versionOptions}
            value={String(version ?? meta?.latest ?? '')}
            onChange={(value) => setVersion(Number(value))}
          />
        ) : versionOptions.length === 1 ? (
          <span className="text-xs text-text-meta">{versionOptions[0].label}</span>
        ) : null}
        {showPager ? (
          <div className="flex items-center gap-1" data-testid="exhibit-viewer-pager">
            <Button
              size="sm"
              variant="quiet"
              icon={<ChevronLeft size={16} aria-hidden="true" />}
              aria-label={t('exhibits.prevPage')}
              disabled={pager.current <= 0}
              onClick={() => sendPager(pagerCommand('prev'))}
            />
            <span className="min-w-[48px] text-center text-xs text-text-muted" data-testid="exhibit-viewer-position">
              {t('exhibits.pagePosition', { current: pager.current + 1, total: pager.total })}
            </span>
            <Button
              size="sm"
              variant="quiet"
              icon={<ChevronRight size={16} aria-hidden="true" />}
              aria-label={t('exhibits.nextPage')}
              disabled={pager.current >= pager.total - 1}
              onClick={() => sendPager(pagerCommand('next'))}
            />
          </div>
        ) : null}
      </div>
      <div className="relative min-h-0 flex-1">
        {page ? (
          <iframe
            ref={frameRef}
            title={meta?.title || t('exhibits.frameTitle')}
            srcDoc={page.html}
            sandbox={HTML_PREVIEW_SANDBOX}
            onLoad={handleLoad}
            className="block h-full w-full border-0 bg-transparent"
            data-testid="exhibit-viewer-frame"
          />
        ) : null}
        {!loaded ? (
          <div
            className="absolute inset-0 flex items-center justify-center gap-2 bg-bg text-sm text-text-muted"
            data-testid="exhibit-viewer-loading"
          >
            <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />
            {t('exhibits.loading')}
          </div>
        ) : null}
      </div>
    </div>
  );
}
