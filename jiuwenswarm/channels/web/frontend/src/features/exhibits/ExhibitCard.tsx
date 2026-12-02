import { useTranslation } from 'react-i18next';
import { Button } from '../../components/ui';
import type { ExhibitResult } from '../../types/message';
import { openExhibitInPanel } from './exhibitArtifact';

/** Compact card for an exhibit tool result in the chat; Open shows the exhibit in the right-hand panel. */
export function ExhibitCard({ exhibit }: { exhibit: ExhibitResult }) {
  const { t } = useTranslation();
  return (
    <div
      className="my-2 flex max-w-full flex-col gap-2 rounded-xl border border-border bg-card p-3"
      data-testid="chat-panel-exhibit-card"
      data-exhibit-id={exhibit.exhibitId}
    >
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium text-text" data-testid="chat-panel-exhibit-card-title">
            {exhibit.title || t('exhibits.untitled')}
          </div>
          <div className="mt-0.5 text-xs text-text-meta">
            {t(`exhibits.view.${exhibit.view}`)} · {t('exhibits.versionLabel', { version: exhibit.version })}
          </div>
        </div>
        <Button size="sm" onClick={() => openExhibitInPanel(exhibit)} data-testid="chat-panel-exhibit-card-open">
          {t('exhibits.open')}
        </Button>
      </div>
      {exhibit.notes?.length ? (
        <ul className="m-0 list-disc pl-5 text-xs text-text-muted" data-testid="chat-panel-exhibit-card-notes">
          {exhibit.notes.map((note, index) => (
            <li key={index}>{note}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
