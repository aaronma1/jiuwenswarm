import { webRequest } from '../../services/webClient';
import { getGatewayApiRoot } from '../../utils/env';
import { buildLibBase, type ExhibitDataParams } from './exhibitBridge';
import { readEditResult, type EditAction, type EditOp, type EditResult } from './exhibitEdit';
import type { ExhibitView } from '../../types/message';

export type ExhibitKind = '' | 'slides' | 'document';

export interface ExhibitVersionInfo {
  version: number;
  created_at?: string;
  summary?: string;
  /** The user changed this version by hand in the viewer. */
  edited_by_user?: boolean;
}

export interface ExhibitMeta {
  exhibit_id: string;
  title: string;
  /** '' for a freeform exhibit; 'slides' or 'document' for a preset (its view is fixed). */
  kind: ExhibitKind;
  view: ExhibitView;
  versions: ExhibitVersionInfo[];
  latest: number;
  /** The version the viewer opens: the one the user last picked, else the latest. */
  selected?: number;
}

/** What the viewer's Export menu can offer: files made on the gateway, and a PNG the page draws of itself. */
export type ExhibitExportFormat = 'html' | 'md' | 'md-zip' | 'pdf' | 'png';

export interface ExhibitPage {
  html: string;
  version: number;
  kind: ExhibitKind;
  view: ExhibitView;
  /** The page draws its own buttons beside charts and diagrams (Edit data is there, not in the header). */
  items?: boolean;
  /** The formats the Export menu offers for this version in this view, in menu order. */
  exports?: ExhibitExportFormat[];
  /** The stored text's revision (sha1), sent back with edits; only with edit. */
  rev?: string;
}

const REQUEST_OPTIONS = { timeoutMs: 30_000 };

/** Absolute http(s) URL prefix the page loads its libraries from; it must end with '/'. */
export function libBase(): string {
  return buildLibBase(getGatewayApiRoot(), window.location.origin);
}

export function getExhibit(exhibitId: string): Promise<ExhibitMeta> {
  return webRequest<ExhibitMeta>('exhibit.get', { exhibit_id: exhibitId }, REQUEST_OPTIONS);
}

export function getExhibitPage(
  exhibitId: string,
  version: number | undefined,
  view: ExhibitView,
  lang?: string,
  edit?: boolean,
): Promise<ExhibitPage> {
  return webRequest<ExhibitPage>(
    'exhibit.page',
    {
      exhibit_id: exhibitId,
      ...(version ? { version } : {}),
      view,
      lib_base: libBase(),
      ...(lang ? { lang } : {}),
      ...(edit ? { edit: true } : {}),
    },
    REQUEST_OPTIONS,
  );
}

/**
 * Hand edits made in the viewer: operations on the stamped page, or undo / redo / heartbeat / release.
 * Heartbeat and release answer {}; the others answer an EditResult.
 */
export async function editExhibit(params: {
  exhibitId: string;
  editSession: string;
  baseRev?: string;
  fromVersion?: number;
  ops?: EditOp[];
  action?: EditAction;
}): Promise<EditResult> {
  const result = await webRequest<unknown>(
    'exhibit.edit',
    {
      exhibit_id: params.exhibitId,
      edit_session: params.editSession,
      ...(params.baseRev ? { base_rev: params.baseRev } : {}),
      ...(params.fromVersion ? { from_version: params.fromVersion } : {}),
      ...(params.ops ? { ops: params.ops } : { action: params.action }),
    },
    REQUEST_OPTIONS,
  );
  return readEditResult(result);
}

export interface ExhibitExportFile {
  file_name: string;
  mime_type: string;
  content_base64: string;
}

/** A PDF can take the gateway's headless browser up to 90 s. */
const EXPORT_OPTIONS = { timeoutMs: 150_000 };

export function exportExhibit(params: {
  exhibitId: string;
  format: Exclude<ExhibitExportFormat, 'png'>;
  version?: number;
  view?: ExhibitView;
  item?: string;
  itemName?: string;
}): Promise<ExhibitExportFile> {
  return webRequest<ExhibitExportFile>(
    'exhibit.export',
    {
      exhibit_id: params.exhibitId,
      format: params.format,
      ...(params.version ? { version: params.version } : {}),
      ...(params.view ? { view: params.view } : {}),
      ...(params.item ? { item: params.item } : {}),
      ...(params.itemName ? { item_name: params.itemName.slice(0, 80) } : {}),
    },
    EXPORT_OPTIONS,
  );
}

/** Hand a file to the browser as a download. */
export function downloadFile(fileName: string, url: string): void {
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.append(link);
  link.click();
  link.remove();
}

/** Download an exported file from its base64 content. */
export function downloadExport(file: ExhibitExportFile): void {
  const bytes = Uint8Array.from(atob(file.content_base64), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: file.mime_type }));
  downloadFile(file.file_name, url);
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function exhibitData(params: ExhibitDataParams): Promise<{ value?: unknown }> {
  return webRequest<{ value?: unknown }>('exhibit.data', { ...params }, REQUEST_OPTIONS);
}

export function updateExhibit(
  exhibitId: string,
  patch: { view?: ExhibitView; title?: string; pinned?: boolean; selected?: number },
): Promise<ExhibitMeta & { pinned: boolean }> {
  return webRequest<ExhibitMeta & { pinned: boolean }>('exhibit.update', { exhibit_id: exhibitId, ...patch }, REQUEST_OPTIONS);
}

/** 'freeform' or the kind of an old preset; a freeform exhibit in the slides or document format reads as that. */
export type ExhibitDisplayKind = 'freeform' | 'slides' | 'document' | 'charts';

export interface ExhibitSummary {
  exhibit_id: string;
  title: string;
  summary: string;
  kind: ExhibitDisplayKind;
  created_at: string;
  updated_at: string;
  latest: number;
  /** The version the gallery pictures: the one the user last picked, else the latest. */
  selected?: number;
  pinned: boolean;
}

export interface ExhibitList {
  exhibits: ExhibitSummary[];
  total: number;
  offset: number;
}

/** Exhibits in gallery order: pinned first (earliest pinned at the top), then newest first. */
export function listExhibits(params: { query?: string; offset?: number; limit?: number }): Promise<ExhibitList> {
  return webRequest<ExhibitList>('exhibit.list', { ...params }, REQUEST_OPTIONS);
}

export function deleteExhibits(exhibitIds: string[]): Promise<{ deleted: string[]; missing: string[] }> {
  return webRequest<{ deleted: string[]; missing: string[] }>('exhibit.delete', { exhibit_ids: exhibitIds }, REQUEST_OPTIONS);
}

export interface ExhibitPicture {
  version: number;
  /** A PNG data URL, or null when no picture can be made (no browser): show the live page instead. */
  image: string | null;
  /** False for an older picture shown while a new one is made. */
  current: boolean;
}

/** A picture can take a headless browser up to 40 s to make, and others may be queued before it. */
const PICTURE_OPTIONS = { timeoutMs: 120_000 };

export function getExhibitPicture(exhibitId: string, version: number, dark: boolean): Promise<ExhibitPicture> {
  return webRequest<ExhibitPicture>('exhibit.picture', { exhibit_id: exhibitId, version, dark }, PICTURE_OPTIONS);
}

/** The gallery's live preview: a calm copy of the page that reads a copy of the saved data and keeps nothing. */
export function getExhibitPreviewPage(exhibitId: string, version: number): Promise<ExhibitPage> {
  return webRequest<ExhibitPage>(
    'exhibit.page',
    { exhibit_id: exhibitId, version, view: 'page', lib_base: libBase(), thumbnail: true },
    REQUEST_OPTIONS,
  );
}
