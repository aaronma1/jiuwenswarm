import type { ArtifactItem } from '../../components/ArtifactsPanel/artifactCollection';
import { registerPreviewableArtifact } from '../../components/ArtifactsPanel/artifactPreviewRegistry';
import { EXHIBIT_PREVIEW_MIME } from '../../components/ArtifactsPanel/filePreviewModel';
import type { ExhibitResult } from '../../types/message';
import { openArtifactPanelForActiveMode } from '../artifactPanelOpen';
import { exhibitRefreshEvent } from './exhibitBridge';

const ID_PREFIX = 'exhibit:';

export function exhibitArtifactId(exhibitId: string): string {
  return `${ID_PREFIX}${exhibitId}`;
}

export function exhibitArtifactFromResult(exhibit: ExhibitResult): ArtifactItem {
  return {
    id: exhibitArtifactId(exhibit.exhibitId),
    name: exhibit.title || exhibit.exhibitId,
    mimeType: EXHIBIT_PREVIEW_MIME,
    source: 'message',
    exhibit: { exhibitId: exhibit.exhibitId, version: exhibit.version, view: exhibit.view },
  };
}

/**
 * Rebuild an exhibit item from its id alone. The registry is in memory, so after a reload the panel's
 * persisted selection has no registered item; the viewer then opens the latest version and reads the
 * title itself.
 */
export function exhibitArtifactFromId(id: string | undefined): ArtifactItem | null {
  if (!id || !id.startsWith(ID_PREFIX) || id.length === ID_PREFIX.length) return null;
  const exhibitId = id.slice(ID_PREFIX.length);
  return { id, name: exhibitId, mimeType: EXHIBIT_PREVIEW_MIME, source: 'message', exhibit: { exhibitId } };
}

/** Register the exhibit as a previewable item and open it in the right-hand panel. Safe to call on every click. */
export function openExhibitInPanel(exhibit: ExhibitResult): void {
  const item = exhibitArtifactFromResult(exhibit);
  registerPreviewableArtifact(item);
  openArtifactPanelForActiveMode(item.id);
  window.dispatchEvent(exhibitRefreshEvent(exhibit.exhibitId));
}
