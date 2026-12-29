/**
 * Country starter packs (W2) — workbooks assembled from a recipe.
 *
 * List the available packs with the datasets and settings each one states,
 * then build one: the backend runs the recipe's importers for the country and
 * returns a merged workbook fragment ready to apply.
 */
import { API_BASE } from 'app/constants';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';

export interface StarterPack {
  iso3: string;
  year: number | string;
  label: string;
  description: string;
  slots: string[];
  /** What the pack fetches: the datasets of each step and every setting it states. */
  steps: Array<{ slot?: string; datasets: string[]; filters?: Record<string, unknown> }>;
}

export interface StarterPackBuild {
  iso3: string;
  /** Absent for a model of the user's own datasets. */
  year?: number | string;
  label: string;
  datasetIds: string[];
  countryIso: string;
  fragment: WorkbookFragment;
}

export async function listStarterPacks(): Promise<StarterPack[]> {
  const resp = await fetch(`${API_BASE}/api/import/starter-packs`);
  if (!resp.ok) throw new Error(`Starter packs failed (${resp.status})`);
  return (await resp.json()).packs ?? [];
}

/** Datasets of one build, and the settings of each. */
export interface DatasetChoice {
  datasets: string[];
  filters: Record<string, Record<string, unknown>>;
}

/** Fetch the chosen datasets for a country and put them together in one call. */
export async function buildLocationModel(iso3: string, choice: DatasetChoice): Promise<StarterPackBuild> {
  const resp = await fetch(
    `${API_BASE}/api/import/location-model/${encodeURIComponent(iso3)}`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ secrets: {}, ...choice }) },
  );
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`Model build failed (${resp.status}): ${detail}`);
  }
  const body = await resp.json();
  return {
    iso3: body.iso3, label: body.label,
    datasetIds: body.dataset_ids ?? [], countryIso: body.country_iso, fragment: body.fragment,
  };
}

export async function buildStarterPack(iso3: string, year: number | string): Promise<StarterPackBuild> {
  const resp = await fetch(
    `${API_BASE}/api/import/starter-packs/${encodeURIComponent(iso3)}/${encodeURIComponent(String(year))}/build`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ secrets: {} }) },
  );
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`Build failed (${resp.status}): ${detail}`);
  }
  const body = await resp.json();
  return {
    iso3: body.iso3, year: body.year, label: body.label,
    datasetIds: body.dataset_ids ?? [], countryIso: body.country_iso,
    fragment: body.fragment,
  };
}
