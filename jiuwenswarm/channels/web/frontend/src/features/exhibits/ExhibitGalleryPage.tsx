import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type RefObject } from 'react';
import {
  AlertCircle,
  ArrowLeft,
  AtSign,
  BarChart3,
  Copy,
  FileText,
  LayoutDashboard,
  LoaderCircle,
  MoreHorizontal,
  PencilLine,
  Pin,
  Presentation,
  Trash2,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  Input,
  PageHeader,
  PageToolbarSearch,
  toast,
} from '../../components/ui';
import { ExhibitViewer } from './ExhibitViewer';
import {
  deleteExhibits,
  getExhibitPicture,
  getExhibitPreviewPage,
  listExhibits,
  updateExhibit,
  type ExhibitDisplayKind,
  type ExhibitSummary,
} from './exhibitApi';
import { EXHIBIT_SAVED_EVENT, exhibitErrorCode } from './exhibitBridge';
import {
  applyPin,
  cardColumns,
  pictureKey,
  planPictures,
  previewWindow,
  splitGallery,
  type PictureSlot,
} from './galleryModel';
import { sendToChat } from './exhibitChat';
import { useDarkMode } from './useDarkMode';
import { referenceFor } from './viewerModel';
import './ExhibitGallery.css';

const PAGE_SIZE = 200;
/** The most exhibit.list returns at once (LIST_LIMIT_MAX in extensions/exhibit/extension.py). */
const LIST_LIMIT_MAX = 500;
/** While the list is shown, it is read again this often, so exhibits saved elsewhere appear. */
const REFRESH_INTERVAL_MS = 5_000;
const SEARCH_DELAY_MS = 200;
/** Load the next page of the list when the scroll is this close to the bottom. */
const LOAD_MORE_MARGIN = 600;
/** Pictures are made at three times the card size; the live preview is laid out at the same size. */
const PREVIEW_WIDTH = 1080;
const PREVIEW_HEIGHT = 648;

/**
 * Pictures already fetched, kept while the app is open so revisiting the page doesn't ask again.
 * A null value means no picture can be made (no browser): the thumbnail shows the live page.
 * Keys of pictures that were out of date when fetched are in stalePictures and are asked again on
 * the next visit, when the gateway has made the new one.
 */
const pictureCache = new Map<string, string | null>();
const stalePictures = new Set<string>();

interface SlotEntry {
  el: HTMLElement;
  exhibitId: string;
  version: number;
}

/**
 * Asks for thumbnail pictures as the list scrolls: only for thumbnails near what is shown, a few
 * at a time, nearest the middle first (see planPictures).
 */
function useGalleryPictures(scrollRef: RefObject<HTMLElement | null>, dark: boolean) {
  const slots = useRef(new Map<string, SlotEntry>());
  const asking = useRef(new Set<string>());
  const anyFailed = useRef([...pictureCache.values()].some((value) => value === null));
  const errored = useRef(new Set<string>());
  const lastTop = useRef(0);
  const heading = useRef(1);
  const frame = useRef(0);
  const mounted = useRef(true);
  const [, setTick] = useState(0);
  const [live, setLive] = useState<ReadonlySet<string>>(new Set());
  const rollRef = useRef<() => void>(() => undefined);

  const rollSoon = useCallback(() => {
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      rollRef.current();
    });
  }, []);

  useEffect(() => {
    mounted.current = true;
    for (const key of stalePictures) pictureCache.delete(key);
    stalePictures.clear();
    return () => {
      mounted.current = false;
      cancelAnimationFrame(frame.current);
    };
  }, []);

  const roll = useCallback(() => {
    const scroller = scrollRef.current;
    if (!scroller || !mounted.current) return;
    const box = scroller.getBoundingClientRect();
    if (scroller.scrollTop !== lastTop.current) {
      heading.current = scroller.scrollTop > lastTop.current ? 1 : -1;
      lastTop.current = scroller.scrollTop;
    }
    const list: PictureSlot[] = [];
    for (const [key, entry] of slots.current) {
      const rect = entry.el.getBoundingClientRect();
      list.push({
        key,
        top: rect.top,
        bottom: rect.bottom,
        asked: pictureCache.has(key) || asking.current.has(key) || errored.current.has(key),
        failed: pictureCache.get(key) === null,
      });
    }
    const plan = planPictures(list, previewWindow(box), asking.current.size, heading.current, anyFailed.current);
    setLive((current) => {
      const next = new Set(plan.live);
      return next.size === current.size && [...next].every((key) => current.has(key)) ? current : next;
    });
    for (const key of plan.ask) {
      const entry = slots.current.get(key);
      if (!entry) continue;
      asking.current.add(key);
      getExhibitPicture(entry.exhibitId, entry.version, dark)
        .then((picture) => {
          pictureCache.set(key, picture.image);
          if (picture.image === null) anyFailed.current = true;
          else if (!picture.current) stalePictures.add(key);
        })
        .catch(() => {
          errored.current.add(key); // a failed request (not a missing browser): leave the placeholder
        })
        .finally(() => {
          asking.current.delete(key);
          if (!mounted.current) return;
          setTick((value) => value + 1);
          rollSoon();
        });
    }
  }, [dark, rollSoon, scrollRef]);

  useEffect(() => {
    rollRef.current = roll;
    rollSoon();
  }, [roll, rollSoon]);

  const register = useCallback(
    (key: string, el: HTMLElement | null, exhibitId: string, version: number) => {
      if (el) slots.current.set(key, { el, exhibitId, version });
      else slots.current.delete(key);
      rollSoon();
    },
    [rollSoon],
  );

  return { register, rollSoon, live };
}

function KindIcon({ kind, size = 16 }: { kind: ExhibitDisplayKind; size?: number }) {
  const Icon = kind === 'slides' ? Presentation : kind === 'document' ? FileText : kind === 'charts' ? BarChart3 : LayoutDashboard;
  return <Icon size={size} aria-hidden="true" className="exhibit-gallery__kind" />;
}

/** The live page, laid out at picture size and scaled down to the thumbnail; nothing it writes is kept. */
function LivePreview({ exhibitId, version }: { exhibitId: string; version: number }) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [html, setHtml] = useState<string | null>(null);
  const [scale, setScale] = useState(0);

  useEffect(() => {
    let cancelled = false;
    getExhibitPreviewPage(exhibitId, version)
      .then((page) => {
        if (!cancelled) setHtml(page.html);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [exhibitId, version]);

  useEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    const observer = new ResizeObserver((entries) => {
      const width = entries[entries.length - 1]?.contentRect.width ?? 0;
      setScale(width / PREVIEW_WIDTH);
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={boxRef} className="exhibit-gallery__live" aria-hidden="true">
      {html && scale > 0 ? (
        <iframe
          title=""
          tabIndex={-1}
          srcDoc={html}
          sandbox="allow-scripts"
          style={{ width: PREVIEW_WIDTH, height: PREVIEW_HEIGHT, transform: `scale(${scale})` }}
        />
      ) : null}
    </div>
  );
}

function Thumb({
  item,
  dark,
  live,
  register,
  mini = false,
}: {
  item: ExhibitSummary;
  dark: boolean;
  live: ReadonlySet<string>;
  register: (key: string, el: HTMLElement | null, exhibitId: string, version: number) => void;
  mini?: boolean;
}) {
  const shown = item.selected ?? item.latest; // the version the user last picked, else the latest
  const key = pictureKey(item.exhibit_id, shown, dark, item.updated_at);
  const image = pictureCache.get(key);
  const ref = useCallback(
    (el: HTMLDivElement | null) => register(key, el, item.exhibit_id, shown),
    [key, item.exhibit_id, shown, register],
  );
  return (
    <div ref={ref} className={`exhibit-gallery__thumb${mini ? ' exhibit-gallery__thumb--mini' : ''}`}>
      {image ? (
        <img src={image} alt="" decoding="async" />
      ) : image === null && live.has(key) ? (
        <LivePreview exhibitId={item.exhibit_id} version={shown} />
      ) : (
        <span className="exhibit-gallery__skeleton">
          <KindIcon kind={item.kind} size={mini ? 14 : 28} />
        </span>
      )}
    </div>
  );
}

interface ItemActions {
  onOpen: (item: ExhibitSummary) => void;
  onPin: (item: ExhibitSummary) => void;
  onRename: (item: ExhibitSummary) => void;
  onDelete: (item: ExhibitSummary) => void;
  onMention: (item: ExhibitSummary) => void;
  onCopyReference: (item: ExhibitSummary) => void;
}

function ItemButtons({ item, actions }: { item: ExhibitSummary; actions: ItemActions }) {
  const { t } = useTranslation();
  const [menuOpen, setMenuOpen] = useState(false);
  const title = item.title || t('exhibits.untitled');
  const pinLabel = item.pinned ? t('exhibits.gallery.unpin') : t('exhibits.gallery.pin');
  return (
    <span className="exhibit-gallery__actions">
      <button
        type="button"
        className={`exhibit-gallery__icon-button${item.pinned ? ' is-on' : ''}`}
        aria-pressed={item.pinned}
        aria-label={`${pinLabel} ${title}`}
        title={pinLabel}
        onClick={() => actions.onPin(item)}
        data-testid="exhibit-gallery-pin"
      >
        <Pin size={15} aria-hidden="true" />
      </button>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenuTrigger
          className="exhibit-gallery__icon-button"
          aria-label={t('exhibits.gallery.moreActionsFor', { title })}
          title={t('exhibits.gallery.moreActions')}
          data-testid="exhibit-gallery-more"
        >
          <MoreHorizontal size={15} aria-hidden="true" />
        </DropdownMenuTrigger>
        <DropdownMenuContent side="bottom" align="end">
          <DropdownMenuItem icon={<AtSign size={15} />} onSelect={() => actions.onMention(item)}>
            {t('exhibits.mention')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<Copy size={15} />} onSelect={() => actions.onCopyReference(item)}>
            {t('exhibits.copyReference')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<PencilLine size={15} />} onSelect={() => actions.onRename(item)}>
            {t('exhibits.gallery.rename')}
          </DropdownMenuItem>
          <DropdownMenuItem icon={<Trash2 size={15} />} danger onSelect={() => actions.onDelete(item)}>
            {t('exhibits.gallery.delete')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </span>
  );
}

/** The Exhibits page in the sidebar: every saved exhibit, searchable, with pin, rename and delete. */
export function ExhibitGalleryPage() {
  const { t, i18n } = useTranslation();
  const dark = useDarkMode();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<ExhibitSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [loadingMore, setLoadingMore] = useState(false);
  const [reload, setReload] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const shownCount = useRef(0);
  const [columns, setColumns] = useState(1);
  const [openItem, setOpenItem] = useState<ExhibitSummary | null>(null);
  const [renaming, setRenaming] = useState<ExhibitSummary | null>(null);
  const [newTitle, setNewTitle] = useState('');
  const [deleting, setDeleting] = useState<ExhibitSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const { register, rollSoon, live } = useGalleryPictures(scrollRef, dark);

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(query.trim()), SEARCH_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    let cancelled = false;
    setStatus((current) => (current === 'ready' ? current : 'loading'));
    listExhibits({ query: search || undefined, offset: 0, limit: PAGE_SIZE })
      .then((list) => {
        if (cancelled) return;
        setItems(list.exhibits);
        setTotal(list.total);
        setStatus('ready');
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        setStatus('error');
      });
    return () => {
      cancelled = true;
    };
  }, [search, reload]);

  shownCount.current = items.length;

  useEffect(() => {
    // A quiet re-read of the list: keeps what is shown on failure and keeps pages already scrolled in.
    if (!refresh) return undefined;
    let cancelled = false;
    const limit = Math.min(LIST_LIMIT_MAX, Math.max(PAGE_SIZE, shownCount.current));
    listExhibits({ query: search || undefined, offset: 0, limit })
      .then((list) => {
        if (cancelled) return;
        setItems(list.exhibits);
        setTotal(list.total);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // Only a refresh request re-reads; a new search is loaded by the effect above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refresh]);

  useEffect(() => {
    // The list was read once when the page opened; read it again when an exhibit is saved, when the
    // window comes back into view, and every little while, so new exhibits show up without leaving the page.
    if (openItem) return undefined;
    const bump = () => {
      if (document.visibilityState === 'visible') setRefresh((value) => value + 1);
    };
    window.addEventListener(EXHIBIT_SAVED_EVENT, bump);
    window.addEventListener('focus', bump);
    document.addEventListener('visibilitychange', bump);
    const timer = window.setInterval(bump, REFRESH_INTERVAL_MS);
    return () => {
      window.removeEventListener(EXHIBIT_SAVED_EVENT, bump);
      window.removeEventListener('focus', bump);
      document.removeEventListener('visibilitychange', bump);
      window.clearInterval(timer);
    };
  }, [openItem]);

  const loadMore = useCallback(() => {
    if (loadingMore || items.length >= total) return;
    setLoadingMore(true);
    listExhibits({ query: search || undefined, offset: items.length, limit: PAGE_SIZE })
      .then((list) => {
        setItems((current) => {
          const seen = new Set(current.map((item) => item.exhibit_id));
          return [...current, ...list.exhibits.filter((item) => !seen.has(item.exhibit_id))];
        });
        setTotal(list.total);
      })
      .catch(() => undefined)
      .finally(() => setLoadingMore(false));
  }, [items.length, loadingMore, search, total]);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller) return undefined;
    const observer = new ResizeObserver((entries) => {
      setColumns(cardColumns(entries[entries.length - 1]?.contentRect.width ?? 0));
      rollSoon();
    });
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [rollSoon, openItem]);

  const onScroll = useCallback(() => {
    rollSoon();
    const scroller = scrollRef.current;
    if (scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < LOAD_MORE_MARGIN) loadMore();
  }, [loadMore, rollSoon]);

  const dateFormat = useMemo(
    () => new Intl.DateTimeFormat(i18n.resolvedLanguage ?? i18n.language, { dateStyle: 'medium', timeStyle: 'short' }),
    [i18n.language, i18n.resolvedLanguage],
  );
  const stamp = useCallback(
    (iso: string) => {
      const date = new Date(iso);
      return Number.isNaN(date.getTime()) ? '' : dateFormat.format(date);
    },
    [dateFormat],
  );

  const failed = useCallback(
    (err: unknown) => {
      const notFound = exhibitErrorCode(err) === 'exhibit_not_found';
      toast.open({ content: notFound ? t('exhibits.notFound') : t('exhibits.gallery.actionFailed'), variant: 'error' });
      if (notFound) setReload((value) => value + 1);
    },
    [t],
  );

  const actions: ItemActions = useMemo(
    () => ({
      onOpen: (item) => setOpenItem(item),
      onPin: (item) => {
        const pinned = !item.pinned;
        setItems((current) => applyPin(current, item.exhibit_id, pinned));
        updateExhibit(item.exhibit_id, { pinned }).catch((err: unknown) => {
          setItems((current) => applyPin(current, item.exhibit_id, !pinned));
          failed(err);
        });
      },
      onRename: (item) => {
        setNewTitle(item.title);
        setRenaming(item);
      },
      onDelete: (item) => setDeleting(item),
      onMention: (item) => {
        const where = sendToChat(`${referenceFor(item.exhibit_id, item.title)} `);
        toast.open({ content: where === 'appended' ? t('exhibits.chat.added') : t('exhibits.chat.newChat'), variant: 'success' });
      },
      onCopyReference: (item) => {
        navigator.clipboard
          .writeText(referenceFor(item.exhibit_id, item.title))
          .then(() => toast.open({ content: t('exhibits.referenceCopied'), variant: 'success' }))
          .catch(() => toast.open({ content: t('exhibits.item.copyFailed'), variant: 'error' }));
      },
    }),
    [failed, t],
  );

  const submitRename = (event: FormEvent) => {
    event.preventDefault();
    const target = renaming;
    const title = newTitle.trim();
    if (!target || !title || busy) return;
    setBusy(true);
    updateExhibit(target.exhibit_id, { title })
      .then((meta) => {
        setItems((current) => current.map((item) => (item.exhibit_id === target.exhibit_id ? { ...item, title: meta.title } : item)));
        setRenaming(null);
      })
      .catch(failed)
      .finally(() => setBusy(false));
  };

  const confirmDelete = () => {
    const target = deleting;
    if (!target || busy) return;
    setBusy(true);
    deleteExhibits([target.exhibit_id])
      .then(() => {
        setItems((current) => current.filter((item) => item.exhibit_id !== target.exhibit_id));
        setTotal((value) => Math.max(0, value - 1));
        setDeleting(null);
      })
      .catch(failed)
      .finally(() => setBusy(false));
  };

  if (openItem) {
    return (
      <div className="exhibit-gallery exhibit-gallery--viewer" data-testid="exhibit-gallery-viewer">
        <div className="exhibit-gallery__viewer-bar">
          <Button
            size="sm"
            variant="quiet"
            icon={<ArrowLeft size={16} aria-hidden="true" />}
            onClick={() => {
              setOpenItem(null);
              setReload((value) => value + 1); // its title or versions may have changed
            }}
            data-testid="exhibit-gallery-back"
          >
            {t('exhibits.gallery.back')}
          </Button>
        </div>
        <div className="exhibit-gallery__viewer">
          <ExhibitViewer
            exhibitId={openItem.exhibit_id}
            onDeleted={() => {
              setOpenItem(null);
              setReload((value) => value + 1);
            }}
          />
        </div>
      </div>
    );
  }

  const { cards, rows } = splitGallery(items, columns, Boolean(search));
  const renderRow = (item: ExhibitSummary) => (
    <div key={item.exhibit_id} className="exhibit-gallery__row-wrap" data-testid="exhibit-gallery-row">
      <button type="button" className="exhibit-gallery__row" title={item.title} onClick={() => actions.onOpen(item)}>
        <Thumb item={item} dark={dark} live={live} register={register} mini />
        <span className="exhibit-gallery__row-title">
          <KindIcon kind={item.kind} />
          <span className="exhibit-gallery__name">{item.title || t('exhibits.untitled')}</span>
        </span>
        <span className="exhibit-gallery__date">{t('exhibits.gallery.updated', { date: stamp(item.updated_at) })}</span>
        <span className="exhibit-gallery__date">{t('exhibits.gallery.created', { date: stamp(item.created_at) })}</span>
      </button>
      <ItemButtons item={item} actions={actions} />
    </div>
  );

  return (
    <div ref={rootRef} className="exhibit-gallery" data-testid="exhibit-gallery">
      <div className="exhibit-gallery__header">
        <PageHeader title={t('exhibits.gallery.title')} subtitle={t('exhibits.gallery.subtitle')}>
          <PageToolbarSearch
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onClear={() => setQuery('')}
            placeholder={t('exhibits.gallery.search')}
            aria-label={t('exhibits.gallery.search')}
            measureSelector=".exhibit-gallery"
            inputTestId="exhibit-gallery-search"
          />
        </PageHeader>
      </div>
      <div ref={scrollRef} className="exhibit-gallery__scroll" onScroll={onScroll}>
        {status === 'loading' ? (
          <div className="exhibit-gallery__state" data-testid="exhibit-gallery-loading">
            <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />
            {t('exhibits.gallery.loading')}
          </div>
        ) : status === 'error' ? (
          <div className="exhibit-gallery__state" role="alert" data-testid="exhibit-gallery-error">
            <AlertCircle size={18} aria-hidden="true" />
            <div>{t('exhibits.gallery.loadFailed')}</div>
            {error ? <div className="exhibit-gallery__error-detail">{error}</div> : null}
            <Button size="sm" onClick={() => setReload((value) => value + 1)}>
              {t('exhibits.retry')}
            </Button>
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            id="exhibit-gallery-empty"
            text={search ? t('exhibits.gallery.noMatch') : t('exhibits.gallery.empty')}
          />
        ) : (
          <>
            {cards.length ? (
              <div className="exhibit-gallery__cards">
                {cards.map((item) => (
                  <div key={item.exhibit_id} className="exhibit-gallery__card-wrap" data-testid="exhibit-gallery-card">
                    <button type="button" className="exhibit-gallery__card" onClick={() => actions.onOpen(item)}>
                      <Thumb item={item} dark={dark} live={live} register={register} />
                      <span className="exhibit-gallery__card-body">
                        <span className="exhibit-gallery__card-title">
                          <KindIcon kind={item.kind} />
                          <span className="exhibit-gallery__name">{item.title || t('exhibits.untitled')}</span>
                        </span>
                        <span className="exhibit-gallery__date">
                          {t('exhibits.gallery.updated', { date: stamp(item.updated_at) })}
                        </span>
                      </span>
                    </button>
                    <ItemButtons item={item} actions={actions} />
                  </div>
                ))}
              </div>
            ) : null}
            {rows.length ? <div className="exhibit-gallery__rows">{rows.map(renderRow)}</div> : null}
            {loadingMore ? (
              <div className="exhibit-gallery__state">
                <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />
              </div>
            ) : null}
          </>
        )}
      </div>

      <Dialog
        open={Boolean(renaming)}
        titleId="exhibit-gallery-rename-title"
        className="exhibit-dialog"
        closeDisabled={busy}
        onCancel={() => setRenaming(null)}
      >
        <form onSubmit={submitRename} data-testid="exhibit-gallery-rename">
          <h2 id="exhibit-gallery-rename-title">{t('exhibits.gallery.renameTitle')}</h2>
          <Input
            value={newTitle}
            onChange={setNewTitle}
            maxLength={120}
            disabled={busy}
            aria-label={t('exhibits.gallery.titleLabel')}
            autoFocus
          />
          <footer>
            <Button type="button" disabled={busy} onClick={() => setRenaming(null)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={busy || !newTitle.trim()}>
              {t('common.save')}
            </Button>
          </footer>
        </form>
      </Dialog>

      <Dialog
        open={Boolean(deleting)}
        titleId="exhibit-gallery-delete-title"
        className="exhibit-dialog"
        closeDisabled={busy}
        onCancel={() => setDeleting(null)}
      >
        <div data-testid="exhibit-gallery-delete">
          <h2 id="exhibit-gallery-delete-title">{t('exhibits.gallery.deleteTitle')}</h2>
          <p>{t('exhibits.gallery.deleteWarning', { title: deleting?.title || t('exhibits.untitled') })}</p>
          <footer>
            <Button type="button" disabled={busy} onClick={() => setDeleting(null)}>
              {t('common.cancel')}
            </Button>
            <Button type="button" variant="danger" disabled={busy} onClick={confirmDelete} data-testid="exhibit-gallery-delete-confirm">
              {t('exhibits.gallery.delete')}
            </Button>
          </footer>
        </div>
      </Dialog>
    </div>
  );
}
