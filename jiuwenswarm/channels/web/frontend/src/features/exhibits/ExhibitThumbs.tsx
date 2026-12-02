import { useEffect, useRef, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import type { ThumbSprite } from './exhibitBridge';

const THUMB_WIDTH = 132;

export interface ExhibitThumbsProps {
  view: 'slides' | 'document';
  total: number;
  current: number;
  sprite: ThumbSprite | null;
  onGo: (index: number) => void;
}

/**
 * Every slide or document page as a thumbnail, from the pictures the page draws of itself (numbered
 * placeholders until they arrive). The one shown is marked and kept in view.
 */
export function ExhibitThumbs({ view, total, current, sprite, onGo }: ExhibitThumbsProps) {
  const { t } = useTranslation();
  const listRef = useRef<HTMLDivElement | null>(null);
  const ratio = view === 'slides' ? 9 / 16 : 11 / 8.5;
  const height = Math.round(THUMB_WIDTH * ratio);

  useEffect(() => {
    const on = listRef.current?.children[current] as HTMLElement | undefined;
    on?.scrollIntoView({ block: 'nearest' });
  }, [current]);

  return (
    <nav className="exhibit-thumbs" aria-label={view === 'slides' ? t('exhibits.thumbs.slides') : t('exhibits.thumbs.pages')} data-testid="exhibit-thumbs">
      <div ref={listRef} className="exhibit-thumbs__list">
        {Array.from({ length: total }, (_, i) => {
          let style: CSSProperties = { height };
          let ready = false;
          if (sprite && 'urls' in sprite && sprite.urls[i]) {
            style = { ...style, backgroundImage: `url(${sprite.urls[i]})`, backgroundSize: '100% 100%' };
            ready = true;
          } else if (sprite && 'url' in sprite && i < sprite.pages) {
            const scale = THUMB_WIDTH / sprite.width;
            style = {
              ...style,
              backgroundImage: `url(${sprite.url})`,
              backgroundSize: `${THUMB_WIDTH}px auto`,
              backgroundPosition: `0 ${-i * sprite.step * scale}px`,
            };
            ready = true;
          }
          const label = view === 'slides' ? t('exhibits.thumbs.slide', { n: i + 1 }) : t('exhibits.thumbs.page', { n: i + 1 });
          return (
            <button
              key={i}
              type="button"
              className={`exhibit-thumbs__item${i === current ? ' is-on' : ''}`}
              aria-label={label}
              aria-current={i === current ? 'page' : undefined}
              onClick={() => onGo(i)}
            >
              <span className={`exhibit-thumbs__img${ready ? ' is-ready' : ''}`} style={style} />
              <span className="exhibit-thumbs__n">{i + 1}</span>
            </button>
          );
        })}
      </div>
    </nav>
  );
}
