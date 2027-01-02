/** Topology and consistency analysis of the network (`backend/model/check/routes.py`). Acts on the session model, so the caller pushes the working model first (`onSessionSync`). */
import { PLACE_SESSION } from 'app/place/session';
import { postOr } from 'app/utils/postJson';

export const ANALYSIS_PARTS = ['subnetworks', 'ptdf', 'bodf', 'cycles', 'adjacency', 'incidence'] as const;
export type AnalysisPart = (typeof ANALYSIS_PARTS)[number];
export type CycleBasisMethod = 'bfs-refined' | 'paton';

/** A labelled matrix, or the reason the backend left it out / failed to build it. */
export interface MatrixPayload {
  rows?: string[];
  columns?: string[];
  data?: number[][];
  shape?: number[];
  omitted?: string;
  error?: string;
}

export interface SubNetworkInfo {
  name: string;
  carrier: string;
  buses: string[];
  branches: string[];
  slackBus: string;
  slackGenerator: string;
  ptdf?: MatrixPayload;
  bodf?: MatrixPayload;
}

export interface NetworkAnalysis {
  parts: string[];
  cycleBasisMethod: string;
  subNetworks?: SubNetworkInfo[];
  cycleMatrix?: MatrixPayload;
  adjacency?: MatrixPayload;
  incidence?: MatrixPayload;
}

export interface ConsistencyReport {
  valid: boolean;
  errors: string[];
  warnings: string[];
  strict: string[] | null;
}

export function postNetworkAnalysis(
  include: AnalysisPart[], cycleBasisMethod: CycleBasisMethod, sessionId: string = PLACE_SESSION,
): Promise<NetworkAnalysis> {
  return postOr('/api/analysis/network', { sessionId, include, cycleBasisMethod }, 'Network analysis failed');
}

export function postConsistency(
  strictAll: boolean, checkDtypes: boolean, sessionId: string = PLACE_SESSION,
): Promise<ConsistencyReport> {
  return postOr('/api/analysis/consistency', { sessionId, strict: strictAll ? ['all'] : null, checkDtypes }, 'Consistency check failed');
}
