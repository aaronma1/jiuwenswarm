import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent, type PointerEvent } from 'react';
import { GripVertical, Plus, RotateCcw, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/ui';
import type { ChartInfo, ChartTable } from './exhibitBridge';
import {
  addRow,
  chartNoteKey,
  isEdited,
  moveRow,
  readNumber,
  removeRow,
  setCell,
  setLabel,
  shares,
} from './viewerModel';

const WIDTH_KEY = 'exhibit-data-panel-width';
const MIN_WIDTH = 320;

function savedWidth(): number {
  try {
    const value = Number(localStorage.getItem(WIDTH_KEY));
    return value >= MIN_WIDTH ? value : 400;
  } catch {
    return 400;
  }
}

export interface ExhibitDataPanelProps {
  charts: ChartInfo[];
  chartKey: string | null;
  notes: Record<string, string>;
  onSelect: (key: string) => void;
  onEdit: (key: string, table: ChartTable) => void;
  onReset: (key: string) => void;
  onClose: () => void;
}

/**
 * Edit data: the data behind a chart as a table. Every change goes to the page's chart kit, which
 * redraws the chart, calls the page's onChange and saves the edit with the exhibit's data.
 */
export function ExhibitDataPanel({ charts, chartKey, notes, onSelect, onEdit, onReset, onClose }: ExhibitDataPanelProps) {
  const { t } = useTranslation();
  const panelRef = useRef<HTMLElement | null>(null);
  const [width, setWidth] = useState(savedWidth);
  const chart = charts.find((c) => c.key === chartKey) ?? charts[0];
  const [table, setTable] = useState<ChartTable | null>(chart?.table ?? null);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [dropAt, setDropAt] = useState<{ row: number; after: boolean } | null>(null);

  // The page reports its charts again after each edit: take its table, unless the user is typing in this
  // chart's table (the field would be pulled out from under them). Another chart always replaces it.
  const shownKey = useRef<string | null>(chart?.key ?? null);
  useEffect(() => {
    const typing = panelRef.current?.contains(document.activeElement) && document.activeElement?.tagName === 'INPUT';
    const otherChart = shownKey.current !== (chart?.key ?? null);
    shownKey.current = chart?.key ?? null;
    if (otherChart || !typing) {
      setTable(chart?.table ?? null);
      setTexts({});
    }
  }, [chart]);

  if (!chart || !table) return null;

  const change = (next: ChartTable) => {
    setTable(next);
    onEdit(chart.key, next);
  };
  const edited = isEdited(table, chart.pristine);
  const note = notes[chart.key] ?? '';
  const noteKey = chartNoteKey(note);
  const slices = table.kind === 'slices';
  const shareText = slices ? shares(table) : [];
  const singleName = /^chart( \d+)?$/i.test(chart.name) ? t('exhibits.data.title') : chart.name;

  const startResize = (event: PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const right = panelRef.current?.getBoundingClientRect().right ?? 0;
    const room = panelRef.current?.parentElement?.clientWidth ?? 1200;
    let next = width;
    const move = (e: globalThis.PointerEvent) => {
      next = Math.round(Math.max(MIN_WIDTH, Math.min(right - e.clientX, room - MIN_WIDTH)));
      setWidth(next);
    };
    const up = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', up);
      handle.removeEventListener('pointercancel', up);
      try {
        localStorage.setItem(WIDTH_KEY, String(next));
      } catch {
        /* storage full or blocked: the width just isn't kept */
      }
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', up);
    handle.addEventListener('pointercancel', up);
  };
  const resizeKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const next = Math.max(MIN_WIDTH, width + (event.key === 'ArrowLeft' ? 32 : -32));
    setWidth(next);
    try {
      localStorage.setItem(WIDTH_KEY, String(next));
    } catch {
      /* not kept */
    }
  };

  const drop = (event: DragEvent<HTMLTableRowElement>, row: number) => {
    if (dragFrom === null) return;
    event.preventDefault();
    const box = event.currentTarget.getBoundingClientRect();
    let to = event.clientY > box.top + box.height / 2 ? row + 1 : row;
    if (dragFrom < to) to -= 1;
    change(moveRow(table, dragFrom, to));
    setDragFrom(null);
    setDropAt(null);
  };

  return (
    <>
      <div
        className="exhibit-viewer__resize"
        role="separator"
        aria-orientation="vertical"
        aria-label={t('exhibits.data.resize')}
        aria-valuenow={width}
        tabIndex={0}
        onPointerDown={startResize}
        onKeyDown={resizeKey}
      />
      <aside
        ref={panelRef}
        className="exhibit-data"
        style={{ width }}
        aria-label={t('exhibits.data.title')}
        data-testid="exhibit-data-panel"
      >
        <div className="exhibit-data__head">
          {charts.length > 1 ? (
            <select
              className="exhibit-data__pick"
              aria-label={t('exhibits.data.chart')}
              value={chart.key}
              onChange={(event) => onSelect(event.target.value)}
            >
              {charts.map((c) => (
                <option key={c.key} value={c.key}>
                  {c.name}
                </option>
              ))}
            </select>
          ) : (
            <b className="exhibit-data__name">{singleName}</b>
          )}
          {edited ? <span className="exhibit-data__badge">{t('exhibits.data.edited')}</span> : null}
          <Button size="sm" variant="quiet" icon={<X size={16} aria-hidden="true" />} aria-label={t('exhibits.data.close')} onClick={onClose} />
        </div>
        <div className="exhibit-data__scroll">
          <table>
            <thead>
              <tr>
                <th>{table.head || (table.kind === 'grid' ? t('exhibits.data.label') : '')}</th>
                {table.cols.map((name, j) => (
                  <th key={j} className="num">
                    {table.kind === 'grid' ? (
                      <span className="exhibit-data__series">
                        <span className="exhibit-data__dot" style={{ background: chart.colors[j % (chart.colors.length || 1)] || 'currentColor' }} />
                        {name}
                      </span>
                    ) : (
                      name
                    )}
                  </th>
                ))}
                {slices ? <th className="num">{t('exhibits.data.share')}</th> : null}
                <th aria-label={t('exhibits.data.actions')} />
              </tr>
            </thead>
            <tbody>
              {table.rows.map((row, r) => (
                <tr
                  key={r}
                  className={dropAt?.row === r ? (dropAt.after ? 'drop-after' : 'drop-before') : undefined}
                  draggable={dragFrom === r}
                  onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = 'move';
                    event.dataTransfer.setData('text/plain', String(r));
                  }}
                  onDragEnd={() => {
                    setDragFrom(null);
                    setDropAt(null);
                  }}
                  onDragOver={(event) => {
                    if (dragFrom === null) return;
                    event.preventDefault();
                    const box = event.currentTarget.getBoundingClientRect();
                    setDropAt({ row: r, after: event.clientY > box.top + box.height / 2 });
                  }}
                  onDrop={(event) => drop(event, r)}
                >
                  <td>
                    <span className="exhibit-data__cell">
                      <button
                        type="button"
                        className="exhibit-data__grip"
                        title={t('exhibits.data.moveHint')}
                        aria-label={t('exhibits.data.move', { label: row.label || t('exhibits.data.row') })}
                        onPointerDown={() => setDragFrom(r)}
                        onKeyDown={(event) => {
                          if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
                          event.preventDefault();
                          const to = r + (event.key === 'ArrowUp' ? -1 : 1);
                          change(moveRow(table, r, to));
                          window.requestAnimationFrame(() => {
                            panelRef.current?.querySelectorAll<HTMLButtonElement>('.exhibit-data__grip')[to]?.focus();
                          });
                        }}
                      >
                        <GripVertical size={14} aria-hidden="true" />
                      </button>
                      {slices ? (
                        <span className="exhibit-data__dot" style={{ background: chart.colors[r % (chart.colors.length || 1)] || 'currentColor' }} />
                      ) : null}
                      {row.added ? (
                        <input
                          value={row.label}
                          aria-label={t('exhibits.data.label')}
                          onChange={(event) => change(setLabel(table, r, event.target.value))}
                        />
                      ) : (
                        <span className="exhibit-data__label">{row.label}</span>
                      )}
                    </span>
                  </td>
                  {row.values.map((value, j) => {
                    const id = `${r}:${j}`;
                    const text = texts[id] ?? (value === null || value === undefined ? '' : String(value));
                    const bad = text.trim() !== '' && readNumber(text) === null;
                    return (
                      <td key={j} className="num">
                        <input
                          className={`exhibit-data__num${bad ? ' is-bad' : ''}`}
                          inputMode="decimal"
                          value={text}
                          aria-label={`${table.cols[j] || t('exhibits.data.value')}, ${row.label}`}
                          aria-invalid={bad}
                          onChange={(event) => {
                            const typed = event.target.value;
                            setTexts((current) => ({ ...current, [id]: typed }));
                            change(setCell(table, r, j, readNumber(typed)));
                          }}
                        />
                      </td>
                    );
                  })}
                  {slices ? <td className="num exhibit-data__share">{shareText[r]}</td> : null}
                  <td className="exhibit-data__end">
                    <button
                      type="button"
                      className="exhibit-data__remove"
                      title={t('exhibits.data.removeRow')}
                      aria-label={t('exhibits.data.remove', { label: row.label || t('exhibits.data.row') })}
                      onClick={() => {
                        setTexts({});
                        change(removeRow(table, r));
                      }}
                    >
                      <X size={14} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="exhibit-data__foot">
          <Button
            size="sm"
            icon={<Plus size={14} aria-hidden="true" />}
            onClick={() => {
              change(addRow(table));
              window.requestAnimationFrame(() => {
                const inputs = panelRef.current?.querySelectorAll<HTMLInputElement>('tbody tr:last-child input');
                inputs?.[0]?.focus();
              });
            }}
          >
            {t('exhibits.data.addRow')}
          </Button>
          <Button
            size="sm"
            icon={<RotateCcw size={14} aria-hidden="true" />}
            disabled={!edited}
            title={t('exhibits.data.resetHint')}
            onClick={() => {
              setTexts({});
              onReset(chart.key);
            }}
          >
            {t('exhibits.data.reset')}
          </Button>
          <span className="exhibit-data__note" role="status">
            {noteKey ? t(noteKey) : note}
          </span>
        </div>
      </aside>
    </>
  );
}
