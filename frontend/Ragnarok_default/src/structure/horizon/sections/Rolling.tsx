/**
 * Rolling horizon section — stitch many short solves into one result.
 */
import React, { useState, useEffect } from 'react';
import { PathwayConfig, RollingHorizonConfig, WorkbookModel } from 'app/types';
import { computeWindows, firstWindowRows, hoursToSnapshots, normalizeRollingConfig, rollingHours } from 'structure/horizon/logic/rolling';
import { medianWeightingHours } from 'model/time/logic/resolution';
import { formatTimestamp } from 'app/utils/helpers';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SectionTab, SectionTabs } from 'app/components/primitives';

const MIN_CHUNKS = 1;

export interface RollingSectionProps {
  rollingConfig: RollingHorizonConfig;
  onRollingConfigChange: (config: RollingHorizonConfig) => void;
  pathwayConfig: PathwayConfig;
  maxSnapshots: number;
  snapshotStart: number;
  snapshotEnd: number;
  snapshotWeight: number;
  model: WorkbookModel;
  /** Visible workbook step: write cyclic_state_of_charge / e_cyclic = false (rolling refuses cyclic storage). */
  onMakeNonCyclic?: () => Promise<void> | void;
}

function snapshotTimestamp(model: WorkbookModel, originalIndex: number): string | null {
  const rows = model.snapshots ?? [];
  const row = rows[originalIndex];
  if (!row) return null;
  const raw = String(row.snapshot ?? row.name ?? row.datetime ?? '').trim();
  if (!raw || raw.toLowerCase() === 'now') return null;
  return formatTimestamp(raw) || raw;
}

function stepForChunks(window: number, chunks: number): number {
  const safeChunks = Math.max(1, Math.min(chunks, window));
  return Math.max(1, Math.ceil(window / safeChunks));
}

function chunksFromHorizon(window: number, horizon: number, overlap: number): number {
  const step = Math.max(1, horizon - overlap);
  return Math.max(1, Math.ceil(window / step));
}

/** Why an overlap is shorter than what was typed. */
const CAPPED = 'The overlap was cut: a window must move on by at least one snapshot.';

function horizonFromChunks(window: number, chunks: number, overlap: number): number {
  const step = stepForChunks(window, chunks);
  const cappedOverlap = Math.max(0, Math.min(overlap, step - 1));
  return Math.min(window, step + cappedOverlap);
}

/** The text of a field: blank while nothing is entered. */
function shown(count: number | null, stepHours = 1): string {
  return count === null ? '' : String(count * stepHours);
}

/** `config` with the counts a run uses: the stored hours at the step of the snapshots, or the stored counts of an older project. */
function atStep(config: RollingHorizonConfig, stepHours: number): RollingHorizonConfig {
  return {
    ...config,
    horizonSnapshots: config.horizonHours !== undefined ? hoursToSnapshots(config.horizonHours, stepHours) : config.horizonSnapshots,
    overlapSnapshots: config.overlapHours !== undefined ? hoursToSnapshots(config.overlapHours, stepHours) : config.overlapSnapshots,
  };
}

export function RollingSection({
  rollingConfig: stored,
  onRollingConfigChange,
  pathwayConfig,
  maxSnapshots,
  snapshotStart,
  snapshotEnd,
  model,
  onMakeNonCyclic,
}: RollingSectionProps) {
  const rawWindow = pathwayConfig.enabled ? maxSnapshots : snapshotEnd - snapshotStart;
  // Rows are the workbook's snapshots (no run-time stride); each stands for `stepHours` in the solve.
  const weight = 1;
  const stepHours = medianWeightingHours(model.snapshots) ?? 1;
  const rollingConfig = atStep(stored, stepHours);
  const windowSnapshots = Math.max(1, Math.floor(rawWindow));
  const maxChunks = Math.max(MIN_CHUNKS, windowSnapshots);

  // The stored length is what is solved, also where the windows do not divide the run evenly. null = not entered yet.
  const { horizonSnapshots: horizon, overlapSnapshots: overlap } = normalizeRollingConfig(rollingConfig);
  const stated = horizon !== null && overlap !== null;
  const derivedChunks = stated ? Math.max(MIN_CHUNKS, Math.min(maxChunks, chunksFromHorizon(windowSnapshots, horizon, overlap))) : null;
  const step = stated ? Math.max(1, horizon - overlap) : 1;
  const firstRow = (model.snapshots ?? [])[pathwayConfig.enabled ? 0 : snapshotStart];
  const windows = !stated ? [] : computeWindows(windowSnapshots, horizon, overlap, firstWindowRows(rollingConfig.windowAnchor, firstRow?.snapshot ?? firstRow?.name, step, stepHours));

  const monthMode = rollingConfig.window === 'month';
  const [lookText, setLookText] = useState<string>(String(rollingConfig.lookaheadDays ?? ''));
  useEffect(() => { setLookText(String(rollingConfig.lookaheadDays ?? '')); }, [rollingConfig.lookaheadDays]);
  const commitLook = (raw: string) => {
    const { lookaheadDays: _previous, ...rest } = rollingConfig;
    const days = parseFloat(raw);
    if (!Number.isFinite(days)) {  // empty = not set: no look-ahead
      setLookText('');
      onRollingConfigChange(normalizeRollingConfig(rest));
      return;
    }
    setLookText(String(Math.max(0, days)));
    onRollingConfigChange(normalizeRollingConfig({ ...rest, lookaheadDays: Math.max(0, days) }));
  };
  const setWindowMode = (mode: 'hours' | 'month') => {
    const { window: _w, ...rest } = normalizeRollingConfig(rollingConfig);
    onRollingConfigChange(mode === 'month' ? { ...rest, window: 'month' } : rest);
  };

  const [chunksText, setChunksText] = useState<string>(shown(derivedChunks));
  const [overlapText, setOverlapText] = useState<string>(shown(overlap, stepHours));
  const [lengthText, setLengthText] = useState<string>(shown(horizon, stepHours));
  const [capped, setCapped] = useState(false);

  useEffect(() => { setChunksText(shown(derivedChunks)); }, [derivedChunks]);
  useEffect(() => { setOverlapText(shown(overlap, stepHours)); }, [overlap, stepHours]);
  useEffect(() => { setLengthText(shown(horizon, stepHours)); }, [horizon, stepHours]);

  // Terminal-SOC penalty: blank = automatic (the key is dropped), a number >= 0 is the price per MWh of shortfall.
  const [penaltyText, setPenaltyText] = useState<string>(rollingConfig.terminalSocPenalty === undefined ? '' : String(rollingConfig.terminalSocPenalty));
  useEffect(() => {
    setPenaltyText(rollingConfig.terminalSocPenalty === undefined ? '' : String(rollingConfig.terminalSocPenalty));
  }, [rollingConfig.terminalSocPenalty]);

  const commitPenalty = (raw: string) => {
    const { terminalSocPenalty: _previous, ...rest } = rollingConfig;
    const value = parseFloat(raw);
    if (raw.trim() === '' || !Number.isFinite(value) || value < 0) {
      setPenaltyText('');
      onRollingConfigChange(normalizeRollingConfig(rest));
      return;
    }
    setPenaltyText(String(value));
    onRollingConfigChange(normalizeRollingConfig({ ...rest, terminalSocPenalty: value }));
  };

  const store = (nextHorizon: number | null, nextOverlap: number | null, wasCapped: boolean) => {
    setCapped(wasCapped);
    const { horizonHours: _horizon, overlapHours: _overlap, ...rest } = rollingConfig;
    onRollingConfigChange(normalizeRollingConfig({
      ...rest,
      horizonSnapshots: nextHorizon,
      overlapSnapshots: nextOverlap,
      ...rollingHours(nextHorizon, nextOverlap, stepHours),
    }));
  };

  const commitLength = (raw: string) => {
    if (raw.trim() === '') { store(null, overlap, false); return; }  // emptied: not stated
    const typed = parseFloat(raw);
    if (!Number.isFinite(typed) || typed <= 0) { setLengthText(shown(horizon, stepHours)); return; }
    const nextHorizon = Math.max(1, hoursToSnapshots(typed, stepHours));
    const nextOverlap = overlap === null ? null : Math.min(overlap, nextHorizon - 1);
    setLengthText(String(nextHorizon * stepHours));
    store(nextHorizon, nextOverlap, nextOverlap !== overlap);
  };

  const commitChunks = (raw: string) => {
    const typed = parseInt(raw, 10);
    // The number of windows is worked out from the stored window length: with nothing typed, that length stays.
    if (!Number.isFinite(typed)) { setChunksText(shown(derivedChunks)); return; }
    const parsed = Math.max(MIN_CHUNKS, Math.min(maxChunks, typed));
    const nextStep = stepForChunks(windowSnapshots, parsed);
    const nextOverlap = overlap === null ? null : Math.max(0, Math.min(overlap, nextStep - 1));
    const nextHorizon = horizonFromChunks(windowSnapshots, parsed, nextOverlap ?? 0);
    setChunksText(String(parsed));
    setOverlapText(shown(nextOverlap, stepHours));
    store(nextHorizon, nextOverlap, nextOverlap !== overlap);
  };

  const commitOverlap = (raw: string) => {
    // typed in hours; PyPSA counts snapshots, so it is stored as hours and as ceil(hours / step) snapshots
    if (raw.trim() === '') { store(horizon, null, false); return; }  // emptied: not stated
    const typed = parseFloat(raw);
    if (!Number.isFinite(typed)) { setOverlapText(shown(overlap, stepHours)); return; }
    const parsedHours = Math.max(0, typed);
    const asked = hoursToSnapshots(parsedHours, stepHours);
    const cappedOverlap = horizon === null ? asked : Math.min(asked, horizon - 1);  // the stated length of a window stays
    setOverlapText(String(cappedOverlap * stepHours));
    store(horizon, cappedOverlap, cappedOverlap < asked);
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Rolling horizon</h3>
        <p>Stitch many short solves into one result. Independent from pathway mode; the backend hands each window to PyPSA in turn and forwards storage state.</p>
      </header>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button
            className={`tb-btn sg-solver-btn${!rollingConfig.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => onRollingConfigChange({ ...normalizeRollingConfig(rollingConfig), enabled: false })}
          >
            Off
          </button>
          <button
            className={`tb-btn sg-solver-btn${rollingConfig.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => onRollingConfigChange({ ...normalizeRollingConfig(rollingConfig), enabled: true })}
          >
            On
          </button>
        </div>
      </div>
      {rollingConfig.enabled && (
        <SectionTabs id="rolling" label="Rolling horizon">
          <SectionTab id="windows" label="Windows" problem={!monthMode && !stated && 'The window and the overlap (0 = none) are needed.'}>
            <div className="sg-setting-row">
              <label className="sg-setting-label">Windows</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!monthMode ? '' : ' tb-btn--muted'}`}
                  onClick={() => setWindowMode('hours')}
                >
                  Fixed hours
                </button>
                <button
                  className={`tb-btn sg-solver-btn${monthMode ? '' : ' tb-btn--muted'}`}
                  onClick={() => setWindowMode('month')}
                >
                  Calendar month
                </button>
              </div>
              <p className="sg-setting-hint">
                Calendar month: one window per month, starting on the day below, that also solves the look-ahead days of the next month
                and keeps its own month only; a month&apos;s period budgets apply in full inside its window.
              </p>
            </div>
            {monthMode && (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-rolling-lookahead">Look-ahead (days)</label>
                <input
                  id="rs-rolling-lookahead"
                  type="number"
                  min={0}
                  step={1}
                  className="sg-num-input"
                  placeholder="0"
                  value={lookText}
                  onChange={(e) => setLookText(e.target.value)}
                  onBlur={(e) => commitLook(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                />
              </div>
            )}
            {monthMode && (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-rolling-month-day">Month starts on day</label>
                <NumberDraftInput
                  id="rs-rolling-month-day" className="sg-num-input" min={1} max={28} step={1} integer whenEmpty={1} value={rollingConfig.monthStartDay}
                  onCommit={(day) => {
                    const { monthStartDay: _previous, ...rest } = rollingConfig;
                    onRollingConfigChange(normalizeRollingConfig(day === null ? rest : { ...rest, monthStartDay: day }));
                  }}
                />
                <p className="sg-setting-hint">1 to 28, for a billing or gas month: a later day is not in every month.</p>
              </div>
            )}
            {!monthMode && (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-rolling-anchor">A window starts at</label>
                <input
                  id="rs-rolling-anchor"
                  type="datetime-local"
                  className="sg-num-input"
                  value={(rollingConfig.windowAnchor ?? '').slice(0, 16)}
                  onChange={(e) => {
                    const { windowAnchor: _previous, ...rest } = rollingConfig;
                    onRollingConfigChange(normalizeRollingConfig(e.target.value ? { ...rest, windowAnchor: e.target.value } : rest));
                  }}
                />
                <p className="sg-setting-hint">
                  Blank: at the first snapshot. With a date the other windows start a whole number of steps (window less overlap) from it, so with
                  a step of 168 h each starts on that weekday; the first window is shorter where the run starts in between.
                </p>
              </div>
            )}
            {!monthMode && (<>
            <div className="rolling-input-row">
              <div className="rolling-input">
                <label className="sg-setting-label" htmlFor="rs-rolling-length">Window (hours)</label>
                <input
                  id="rs-rolling-length"
                  type="number"
                  min={stepHours}
                  step={stepHours}
                  className="sg-num-input"
                  value={lengthText}
                  onChange={(e) => setLengthText(e.target.value)}
                  onBlur={(e) => commitLength(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                />
              </div>
              <div className="rolling-input">
                <label className="sg-setting-label" htmlFor="rs-rolling-chunks">or number of windows</label>
                <input
                  id="rs-rolling-chunks"
                  type="number"
                  min={MIN_CHUNKS}
                  max={maxChunks}
                  step={1}
                  className="sg-num-input"
                  value={chunksText}
                  onChange={(e) => setChunksText(e.target.value)}
                  onBlur={(e) => commitChunks(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                />
              </div>
              <div className="rolling-input">
                <label className="sg-setting-label" htmlFor="rs-rolling-overlap">Overlap (hours)</label>
                <input
                  id="rs-rolling-overlap"
                  type="number"
                  min={0}
                  max={horizon === null ? undefined : (horizon - 1) * stepHours}
                  step={stepHours}
                  className="sg-num-input"
                  value={overlapText}
                  onChange={(e) => setOverlapText(e.target.value)}
                  onBlur={(e) => commitOverlap(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                />
              </div>
            </div>
            {capped && <p className="sg-setting-hint" role="status">{CAPPED}</p>}
            <div className="sg-setting-row">
              <div className="rolling-summary">
                {stated
                  ? `${windows.length} window${windows.length === 1 ? '' : 's'} · horizon ${horizon * stepHours}h (${horizon} snapshots) · step ${step * stepHours}h · over ${windowSnapshots} snapshots of ${stepHours}h`
                  : 'Enter the window and the overlap (0 = none): a run is refused without them.'}
              </div>
            </div>
            </>)}
            {!monthMode && <RollingTimeline
              windows={windows}
              total={windowSnapshots}
              model={model}
              snapshotStart={snapshotStart}
              snapshotWeight={weight}
              pathwayEnabled={pathwayConfig.enabled}
            />}
          </SectionTab>
          <SectionTab id="storage" label="Storage at the end">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Terminal SOC target</label>
              <div className="sg-btn-row">
                <button
                  className={`tb-btn sg-solver-btn${!rollingConfig.terminalSoc ? '' : ' tb-btn--muted'}`}
                  onClick={() => onRollingConfigChange({ ...normalizeRollingConfig(rollingConfig), terminalSoc: false })}
                >
                  Off
                </button>
                <button
                  className={`tb-btn sg-solver-btn${rollingConfig.terminalSoc ? '' : ' tb-btn--muted'}`}
                  onClick={() => onRollingConfigChange({ ...normalizeRollingConfig(rollingConfig), terminalSoc: true })}
                >
                  On
                </button>
              </div>
              <p className="sg-setting-hint">
                Off by default. On adds a penalised soft target to the last window (storage ends the horizon with at least its
                starting energy); the run notes declare it.
              </p>
            </div>
            {rollingConfig.terminalSoc && (
              <div className="sg-setting-row">
                <label className="sg-setting-label" htmlFor="rs-rolling-terminal-penalty">Terminal SOC penalty (currency per MWh)</label>
                <input
                  id="rs-rolling-terminal-penalty"
                  type="number"
                  min={0}
                  step="any"
                  className="sg-num-input"
                  placeholder="automatic"
                  value={penaltyText}
                  onChange={(e) => setPenaltyText(e.target.value)}
                  onBlur={(e) => commitPenalty(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                />
                <p className="sg-setting-hint">
                  Price of one MWh of shortfall against the starting energy. Blank = automatic: twice the highest generator
                  marginal cost (above the replacement cost of the energy, so the last window refills when it can), never below 1.
                  The penalty steers the solver only; reported costs exclude it.
                </p>
              </div>
            )}
            <div className="sg-setting-row">
              <label className="sg-setting-label">Cyclic storage</label>
              <p className="sg-setting-hint">
                Rolling horizon carries each window's end state into the next, so cyclic storage (end = start inside a window) is
                refused. This visible step writes cyclic_state_of_charge / e_cyclic = false into the workbook.
              </p>
              <button className="tb-btn" disabled={!onMakeNonCyclic} onClick={() => void onMakeNonCyclic?.()}>
                Make non-cyclic for rolling
              </button>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}

function RollingTimeline({
  windows,
  total,
  model,
  snapshotStart,
  snapshotWeight,
  pathwayEnabled,
}: {
  windows: Array<{ start: number; end: number }>;
  total: number;
  model: WorkbookModel;
  snapshotStart: number;
  snapshotWeight: number;
  pathwayEnabled: boolean;
}) {
  if (total <= 0 || windows.length === 0) return null;
  const pct = (v: number) => (v / total) * 100;

  const originalStart = pathwayEnabled ? 0 : snapshotStart;
  const tsAt = (localIndex: number): string | null =>
    snapshotTimestamp(model, originalStart + localIndex * snapshotWeight);

  const overlapMarks: Array<{ start: number; end: number }> = [];
  for (let i = 0; i < windows.length - 1; i++) {
    const a = windows[i];
    const b = windows[i + 1];
    if (b.start < a.end) {
      overlapMarks.push({ start: b.start, end: a.end });
    }
  }

  const firstTs = tsAt(0);
  const lastTs = tsAt(Math.max(0, total - 1));

  return (
    <div className="rolling-timeline" role="img" aria-label="Rolling horizon schedule">
      {windows.map((w, i) => {
        const startTs = tsAt(w.start);
        const endTs = tsAt(w.end - 1);
        return (
          <div className="rolling-timeline-row" key={i}>
            <span className="rolling-timeline-label">#{i + 1}</span>
            <div className="rolling-timeline-track">
              <div
                className="rolling-timeline-window"
                style={{ left: `${pct(w.start)}%`, width: `${pct(w.end - w.start)}%` }}
                title={`Snapshots ${w.start}–${w.end - 1}`}
              />
              {overlapMarks.map((m, j) => (
                <div
                  key={`o${j}`}
                  className="rolling-timeline-overlap"
                  style={{ left: `${pct(m.start)}%`, width: `${pct(m.end - m.start)}%` }}
                />
              ))}
            </div>
            <span className="rolling-timeline-range">
              {startTs && endTs ? (
                <>
                  <span>{startTs}</span>
                  <span className="rolling-timeline-range-sep">→</span>
                  <span>{endTs}</span>
                </>
              ) : (
                <>{w.start}–{w.end - 1}</>
              )}
            </span>
          </div>
        );
      })}
      <div className="rolling-timeline-axis">
        <span>{firstTs ?? '0'}</span>
        <span>{lastTs ?? String(total)}</span>
      </div>
    </div>
  );
}
