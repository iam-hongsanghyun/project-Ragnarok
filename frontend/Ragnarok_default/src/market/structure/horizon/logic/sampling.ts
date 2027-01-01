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

function primitiveNumber(value: Primitive): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

const MODES: ReadonlyArray<SamplingConfig['mode']> = ['count', 'gap', 'average'];

/** The stated mode; null where it is none of them. */
function statedMode(value: unknown): SamplingConfig['mode'] {
  return MODES.find((mode) => mode === value) ?? null;
}

export function defaultSamplingConfig(): SamplingConfig {
  return {
    enabled: false,
    mode: null,
    blockSize: null,
    blockCount: null,
    gapSnapshots: null,
  };
}

/** A whole number of at least `least`; null where none is stated. */
function count(value: number | null | undefined, least: number): number | null {
  return value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Math.max(least, Math.floor(Number(value)));
}

/** What the mode needs and is not stated, in the words of the fields; empty = the sample is complete. */
export function missingSampling(config: SamplingConfig): string[] {
  const { mode, blockSize, blockCount, gapSnapshots } = config;
  return [
    ...(mode === null ? ['the kind of sampling'] : []),
    ...(blockSize === null ? ['the block size'] : []),
    ...(mode === 'count' && blockCount === null ? ['the number of blocks'] : []),
    ...(mode === 'gap' && gapSnapshots === null ? ['the gap'] : []),
  ];
}

export function normalizeSamplingConfig(config: SamplingConfig): SamplingConfig {
  return {
    enabled: Boolean(config.enabled),
    mode: statedMode(config.mode),
    blockSize: count(config.blockSize, 1),
    blockCount: count(config.blockCount, 1),
    gapSnapshots: count(config.gapSnapshots, 0),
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
  return normalizeSamplingConfig({
    enabled: primitiveBoolean(row.enabled as Primitive, false),
    mode: statedMode(row.mode),
    blockSize: primitiveNumber(row.blockSize as Primitive),
    blockCount: primitiveNumber(row.blockCount as Primitive),
    gapSnapshots: primitiveNumber(row.gapSnapshots as Primitive),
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
 *  average_window_frames. Null while something its mode needs is not stated. */
export function computeSamplingPreview(
  windowSteps: number,
  config: SamplingConfig,
): SamplingPreview | null {
  const cfg = normalizeSamplingConfig(config);
  const size = cfg.blockSize;
  if (size === null || missingSampling(cfg).length > 0) return null;
  const W = Math.max(0, Math.floor(windowSteps));
  if (W <= 0) return { sampledSnapshots: 0, blockCount: 0, scale: 1 };
  const B = Math.min(size, W);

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
    const period = B + (cfg.gapSnapshots ?? 0);
    for (let s = 0; s < W; s += period) blocks.push([s, Math.min(s + B, W)]);
  } else {
    const N = Math.max(1, Math.min(cfg.blockCount ?? 1, Math.floor(W / B)));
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
