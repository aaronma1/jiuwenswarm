import { webRequest } from '../../services/webClient';
import { getGatewayApiRoot } from '../../utils/env';
import { buildLibBase, type ExhibitDataParams } from './exhibitBridge';
import type { ExhibitView } from '../../types/message';

export type ExhibitKind = '' | 'slides' | 'document';

export interface ExhibitVersionInfo {
  version: number;
  created_at?: string;
  summary?: string;
}

export interface ExhibitMeta {
  exhibit_id: string;
  title: string;
  /** '' for a freeform exhibit; 'slides' or 'document' for a preset (its view is fixed). */
  kind: ExhibitKind;
  view: ExhibitView;
  versions: ExhibitVersionInfo[];
  latest: number;
}

export interface ExhibitPage {
  html: string;
  version: number;
  kind: ExhibitKind;
  view: ExhibitView;
}

const REQUEST_OPTIONS = { timeoutMs: 30_000 };

/** Absolute http(s) URL prefix the page loads its libraries from; it must end with '/'. */
export function libBase(): string {
  return buildLibBase(getGatewayApiRoot(), window.location.origin);
}

export function getExhibit(exhibitId: string): Promise<ExhibitMeta> {
  return webRequest<ExhibitMeta>('exhibit.get', { exhibit_id: exhibitId }, REQUEST_OPTIONS);
}

export function getExhibitPage(exhibitId: string, version: number | undefined, view: ExhibitView): Promise<ExhibitPage> {
  return webRequest<ExhibitPage>(
    'exhibit.page',
    { exhibit_id: exhibitId, ...(version ? { version } : {}), view, lib_base: libBase() },
    REQUEST_OPTIONS,
  );
}

export function exhibitData(params: ExhibitDataParams): Promise<{ value?: unknown }> {
  return webRequest<{ value?: unknown }>('exhibit.data', { ...params }, REQUEST_OPTIONS);
}

export function updateExhibit(exhibitId: string, patch: { view?: ExhibitView; title?: string }): Promise<unknown> {
  return webRequest('exhibit.update', { exhibit_id: exhibitId, ...patch }, REQUEST_OPTIONS);
}
