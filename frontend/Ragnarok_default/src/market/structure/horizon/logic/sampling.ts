/**
 * Sampled snapshot blocks ("test run") config — persistence + preview math.
 *
 * Mirrors market/structure/horizon/logic/rolling.ts: a single config row in the
 * RAGNAROK_Sampling workbook sheet, normalize/clone helpers, and a pure
 * preview that applies the SAME clamp/truncate rules as the backend index
 * builder (backend/run/engine/sampling.py sample_block_indices) so the UI summary
 * matches what the solver will actually do.
 *
 * Sampling is the backend "test-run sampling" module: it writes the sampled
 * snapshots and their weightings (objective/generators = window hours / kept
 * hours, stores = the physical step). There is no in-block stride any more:
 * resolution is a visible transform of the workbook (Model → Time → Temporal clustering), so a
 * block is B consecutive rows of the workbook as it stands.
 */
import { GridRow, Primitive, SamplingConfig, WorkbookModel } from 'app/types';

export const SAMPLING_CONFIG_SHEET = 'RAGNAROK_Sampling';

function primitiveBoolean(value: Primitive, fallback: boolean): boolean {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return value !== 0;
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === '1' || normalized === 'yes') return true;
    if (normalized === 'false' || normalized === '0' || normalized === 'no') return false;
  }
  return fallback;
}

function primitiveNumber(value: Primitive, fallback: number): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

export function defaultSamplingConfig(): SamplingConfig {
  return {
    enabled: false,
    mode: 'count',
    blockSize: 168,
    blockCount: 4,
    gapSnapshots: 672,
  };
}

/** A count that is null was emptied and stays empty; `withSamplingDefaults` and the run put the default in its place. */
function count(value: number | null | undefined, fallback: number, least: number): number | null {
  return value === null ? null : Math.max(least, Math.floor(Number(value) || fallback));
}

/** The counts a run uses: an empty one is that of a new project (backend `presets.fill_unset`). */
export function withSamplingDefaults(config: SamplingConfig): SamplingConfig & { blockSize: number; blockCount: number; gapSnapshots: number } {
  const cfg = normalizeSamplingConfig(config);
  return { ...cfg, blockSize: cfg.blockSize ?? 168, blockCount: cfg.blockCount ?? 4, gapSnapshots: cfg.gapSnapshots ?? 672 };
}

export function normalizeSamplingConfig(config: SamplingConfig): SamplingConfig {
  return {
    enabled: Boolean(config.enabled),
    mode: config.mode === 'gap' || config.mode === 'average' ? config.mode : 'count',
    blockSize: count(config.blockSize, 168, 1),
    blockCount: count(config.blockCount, 4, 1),
    gapSnapshots: count(config.gapSnapshots, 0, 0),
    // The backend default is true, so the key is carried only to turn it OFF (sparse). Same rule in
    // backend/run/scenarios/presets.py normalize_sampling_config; the parity fixture pins both.
    ...(config.scaleStartUpCosts === false ? { scaleStartUpCosts: false } : {}),
  };
}

export function cloneSamplingConfig(config: SamplingConfig): SamplingConfig {
  return { ...normalizeSamplingConfig(config) };
}

export function readSamplingConfigFromModel(model: WorkbookModel): SamplingConfig {
  const row = (model[SAMPLING_CONFIG_SHEET] ?? [])[0] ?? {};
  const rawMode = String(row.mode ?? 'count');
  return normalizeSamplingConfig({
    enabled: primitiveBoolean(row.enabled as Primitive, false),
    mode: (rawMode === 'gap' || rawMode === 'average' ? rawMode : 'count'),
    blockSize: row.blockSize === null ? null : primitiveNumber(row.blockSize as Primitive, 168),
    blockCount: row.blockCount === null ? null : primitiveNumber(row.blockCount as Primitive, 4),
    gapSnapshots: row.gapSnapshots === null ? null : primitiveNumber(row.gapSnapshots as Primitive, 672),
    ...(primitiveBoolean(row.scaleStartUpCosts as Primitive, true) ? {} : { scaleStartUpCosts: false }),
  });
}

export function writeSamplingConfigToModel(
  model: WorkbookModel,
  config: SamplingConfig,
): WorkbookModel {
  const normalized = normalizeSamplingConfig(config);
  const configRows: GridRow[] = [{
    enabled: normalized.enabled,
    mode: normalized.mode,
    blockSize: normalized.blockSize,
    blockCount: normalized.blockCount,
    gapSnapshots: normalized.gapSnapshots,
    ...(normalized.scaleStartUpCosts === false ? { scaleStartUpCosts: false } : {}),
  }];
  return { ...model, [SAMPLING_CONFIG_SHEET]: configRows };
}

export function sameSamplingConfig(left: SamplingConfig, right: SamplingConfig): boolean {
  return JSON.stringify(normalizeSamplingConfig(left)) === JSON.stringify(normalizeSamplingConfig(right));
}

export interface SamplingPreview {
  /** Modelled snapshots M (the rows of the sampled blocks). */
  sampledSnapshots: number;
  /** Actual block count after clamping/truncation; for mode 'average', the
   *  number of periods folded into the profile. */
  blockCount: number;
  /** Weight multiplier W / M applied to objective/generators. */
  scale: number;
}

/** Preview of what the backend will sample over a window of `windowSteps`
 *  rows — same clamp/truncate rules as sample_block_indices /
 *  average_window_frames. */
export function computeSamplingPreview(
  windowSteps: number,
  config: SamplingConfig,
): SamplingPreview {
  const cfg = withSamplingDefaults(config);
  const W = Math.max(0, Math.floor(windowSteps));
  if (W <= 0) return { sampledSnapshots: 0, blockCount: 0, scale: 1 };
  const B = Math.min(cfg.blockSize, W);

  if (cfg.mode === 'average') {
    const sampled = B;
    return {
      sampledSnapshots: sampled,
      blockCount: Math.ceil(W / B), // periods folded
      scale: sampled > 0 ? W / sampled : 1,
    };
  }

  const blocks: Array<[number, number]> = [];
  if (cfg.mode === 'gap') {
    const period = B + cfg.gapSnapshots;
    for (let s = 0; s < W; s += period) blocks.push([s, Math.min(s + B, W)]);
  } else {
    const N = Math.max(1, Math.min(cfg.blockCount, Math.floor(W / B)));
    if (N === 1) {
      blocks.push([0, B]);
    } else {
      const spacing = (W - B) / (N - 1);
      let prevEnd = 0;
      for (let i = 0; i < N; i++) {
        const s = Math.max(Math.round(i * spacing), prevEnd);
        const e = Math.min(s + B, W);
        blocks.push([s, e]);
        prevEnd = e;
      }
    }
  }

  let sampled = 0;
  for (const [s, e] of blocks) sampled += e - s;
  return {
    sampledSnapshots: sampled,
    blockCount: blocks.length,
    scale: sampled > 0 ? W / sampled : 1,
  };
}
