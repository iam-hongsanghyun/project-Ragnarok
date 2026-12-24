/** Siting over HTTP: `/api/siting/*`. A potential (a file with places and their greatest MW) is uploaded, planned, previewed and added to the model. */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { Plan } from './logic/plan';

type Row = Record<string, string | number | boolean | null>;

export interface PotentialSummary { id: string; name: string; filename: string; createdAt: string }

/** What was added to the model from a potential, by one Add. */
export interface Applied { application: string; potential: string; name: string; way: string; mw: number; pieces: number; addedAt: string }

export interface Potential extends PotentialSummary {
  kind: 'points' | 'map' | 'raster';
  /** The raster that is read, and every raster of the files with its bands. */
  raster: { width: number; height: number; bands: string[]; others: Array<{ name: string; bands: string[] }> } | null;
  layers: string[];
  columns: string[];
  rows: number;
  sample: Row[];
  crs: string;
  /** Why the file cannot be read as the plan says; '' = it can. */
  error: string;
  points?: boolean;
  proposal?: Record<string, string>;
  plan: Plan;
  availability: { filename: string; series: number; steps: number; start: string; end: string; notes: string[] } | null;
  weather: { source: string; dateFrom: string; dateTo: string; filled: string[]; notes: string[] } | null;
}

/** Generation (weighted MWh) and the residual-load term of one solution. */
export interface MixValue { generation: number; residual?: number }
interface Residual { peakMw: number; aboveZeroMwh: number; surplusMwh: number }

/** The best mix within the stated totals, beside the best for each of the two terms alone. */
export interface MixFacts {
  values: { mix: MixValue; generation: MixValue; residual?: MixValue };
  shape: '' | 'squares' | 'peak' | 'above_zero';
  generationMwh: number;
  totals: Array<{ region: string; carrier: string; totalMw: number; potentialMw: number }>;
  buses: Array<{ bus: string; carrier: string; potentialMw: number; chosenMw: number }>;
  /** Before = load less standing plants; after = also less what enters. The first row is the whole system. */
  residual?: Array<{ region: string; before: Residual; after: Residual }>;
}

export interface Preview {
  canApply: boolean;
  missing: string[];
  blocked: string[];
  notes: string[];
  discountRate: number | null;
  totals: { places: number; /** Cells with capacity; 0 where the potential is no raster. */ cells: number; givenMw: number; attachedMw: number; leftOutMw: number; plants: number; buses: number; busesTakingPart: number; hourlyColumns: number };
  carriers: Array<{ carrier: string; givenMw: number; attachedMw: number; leftOutMw: number; plants: number }>;
  groups: Array<{ bus: string; carrier: string; mw: number; plants: number; availability: number; distanceKm: number; stands: number }>;
  plants: Array<{ name: string; bus: string; carrier: string; class: string; mw: number; availability: number; distanceKm: number; cost: number | null }>;
  leftOut: Array<{ row: number | null; name: string; carrier: string; mw: number; reason: string }>;
  leftOutByReason: Array<{ reason: string; carrier: string; mw: number; places: number }>;
  problems: Array<{ row: number | null; name: string; reason: string }>;
  limits: Row[];
  /** `null` = no mix is asked for, or something it needs is missing. */
  mix: MixFacts | null;
  map: {
    points: Array<{ name: string; carrier: string; mw: number; /** What enters as plants. */ plantMw: number; lat: number; lon: number; buses: string[] }>;
    areas: Array<{ name: string; carrier: string; mw: number; plantMw: number; bus: string | null; distanceKm: number | null; geometry: GeoJSON.Geometry }>;
  };
}

export interface ApplyResult { applied: string; added: Record<string, number>; attachedMw: number; leftOutMw: number; notes: string[]; journalEntry: number | null }

/** What to do where the same potential is in the model already; '' = refuse. */
export type IfApplied = '' | 'replace' | 'add';

const BASE = `${API_BASE}/api/siting`;
const session = `session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`;

async function ask<T>(route: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE}/${route}`, init);
  if (resp.ok) return resp.json() as Promise<T>;
  let detail: unknown;
  try { detail = ((await resp.json()) as { detail?: unknown }).detail; } catch { /* no JSON body */ }
  if (Array.isArray(detail)) detail = detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg}`).join('; ');
  throw new Error(typeof detail === 'string' && detail ? detail : `The request failed (${resp.status}).`);
}

const post = <T>(route: string, body: object) =>
  ask<T>(route, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }) });

const send = <T>(route: string, files: File[], fields: Record<string, string>) => {
  const form = new FormData();
  files.forEach((f) => form.append('file', f));
  form.append('sessionId', DEFAULT_SESSION_ID);
  Object.entries(fields).forEach(([k, v]) => form.append(k, v));
  return ask<T>(route, { method: 'POST', body: form });
};

export const listPotentials = () => ask<{ potentials: PotentialSummary[]; applied: Applied[] }>(`potentials?${session}`);
/** Files that belong together, such as .shp with .dbf, .shx and .prj, go in one upload. */
export const uploadPotential = (files: File[]) => send<Potential>('potentials', files, {});
export const addFiles = (id: string, files: File[]) => send<Potential>(`potentials/${id}/files`, files, {});
export const deletePotential = (id: string) => ask<{ deleted: string }>(`potentials/${id}?${session}`, { method: 'DELETE' });
/** `layer` and `crs` read the file in another way than the stored plan says. */
export const getPotential = (id: string, layer: string, crs: string) =>
  ask<Potential>(`potentials/${id}?${session}&layer=${encodeURIComponent(layer)}&crs=${encodeURIComponent(crs)}`);
export const uploadAvailability = (id: string, file: File, layout: string, timezone: string) =>
  send<Potential>(`potentials/${id}/availability`, [file], { layout, timezone });
export const forgetAvailability = (id: string, kind: 'availability' | 'weather') =>
  ask<Potential>(`potentials/${id}/availability?${session}&kind=${kind}`, { method: 'DELETE' });
export const fillWeather = (id: string, plan: Plan) => post<Potential>('weather', { potentialId: id, plan });
export const previewPlan = (id: string, plan: Plan, ifApplied: IfApplied) => post<Preview>('preview', { potentialId: id, plan, ifApplied });
export const applyPlan = (id: string, plan: Plan, ifApplied: IfApplied) => post<ApplyResult>('apply', { potentialId: id, plan, ifApplied });
export const removeApplied = (applications: string[]) => post<{ removed: Record<string, number>; journalEntry: number | null }>('remove', { applications });
/** Sites of a screening dataset with their MW become a potential. */
export const potentialFromScreening = (datasetId: string, sites: string[], mw: Record<string, number>) =>
  post<Potential>('potentials/from-screening', { datasetId, sites, mw });
