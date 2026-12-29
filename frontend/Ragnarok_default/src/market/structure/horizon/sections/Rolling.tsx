/**
 * Rolling horizon section — stitch many short solves into one result.
 */
import React, { useState, useEffect } from 'react';
import { PathwayConfig, RollingHorizonConfig, WorkbookModel } from 'app/types';
import { computeWindows, firstWindowRows, hoursToSnapshots, normalizeRollingConfig, rollingHours } from 'market/structure/horizon/logic/rolling';
import { medianWeightingHours } from 'model/time/logic/resolution';
import { formatTimestamp } from 'app/utils/helpers';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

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

export function RollingSection({
  rollingConfig,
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
  const windowSnapshots = Math.max(1, Math.floor(rawWindow));
  const maxChunks = windowSnapshots;

  // What the run uses: the stored hours at the step of the snapshots, or the stored counts of an older project.
  const horizon = Math.max(1, rollingConfig.horizonHours !== undefined ? hoursToSnapshots(rollingConfig.horizonHours, stepHours) : rollingConfig.horizonSnapshots);
  const overlap = Math.max(0, Math.min(rollingConfig.overlapHours !== undefined ? hoursToSnapshots(rollingConfig.overlapHours, stepHours) : rollingConfig.overlapSnapshots, horizon - 1));
  const derivedChunks = Math.min(maxChunks, chunksFromHorizon(windowSnapshots, horizon, overlap));
  const step = Math.max(1, horizon - overlap);
  const firstRow = (model.snapshots ?? [])[pathwayConfig.enabled ? 0 : snapshotStart];
  const windows = computeWindows(windowSnapshots, horizon, overlap, firstWindowRows(rollingConfig.windowAnchor, firstRow?.snapshot ?? firstRow?.name, step, stepHours));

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

  const [chunksText, setChunksText] = useState<string>(String(derivedChunks));
  const [overlapText, setOverlapText] = useState<string>(String(overlap * stepHours));

  useEffect(() => { setChunksText(String(derivedChunks)); }, [derivedChunks]);
  useEffect(() => { setOverlapText(String(overlap * stepHours)); }, [overlap, stepHours]);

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

  const commitSizes = (nextHorizon: number, nextOverlap: number, hours: { horizonHours: number; overlapHours: number }) =>
    onRollingConfigChange(normalizeRollingConfig({ ...rollingConfig, horizonSnapshots: nextHorizon, overlapSnapshots: nextOverlap, ...hours }));

  const commitChunks = (raw: string) => {
    const typed = parseInt(raw, 10);
    // The number of windows is worked out from the stored window length: with nothing typed, that length stays.
    if (!Number.isFinite(typed)) { setChunksText(String(derivedChunks)); return; }
    const parsed = Math.max(1, Math.min(maxChunks, typed));
    const nextHorizon = stepForChunks(windowSnapshots, parsed) + overlap;
    setChunksText(String(parsed));
    commitSizes(nextHorizon, overlap, rollingHours(nextHorizon, overlap, stepHours));
  };

  const [sizeNote, setSizeNote] = useState('');
  const commitWindow = (hours: number | null) => {
    if (hours === null || hours <= 0) return;  // nothing typed yet: the window stays
    const nextHorizon = Math.max(1, hoursToSnapshots(hours, stepHours));
    const nextOverlap = Math.min(overlap, nextHorizon - 1);
    setSizeNote(nextOverlap < overlap ? `The overlap became ${nextOverlap * stepHours} h: each window has to settle at least one snapshot.` : '');
    commitSizes(nextHorizon, nextOverlap, { horizonHours: hours, overlapHours: nextOverlap < overlap ? nextOverlap * stepHours : rollingConfig.overlapHours ?? overlap * stepHours });
  };

  const commitOverlap = (raw: string) => {
    // typed in hours; PyPSA counts snapshots, so it is stored as hours and as ceil(hours / step) snapshots
    const typed = parseFloat(raw);
    if (!Number.isFinite(typed)) { setOverlapText(String(overlap * stepHours)); return; }  // nothing typed: the overlap stays
    const parsedHours = Math.max(0, typed);
    const wanted = hoursToSnapshots(parsedHours, stepHours);
    const cappedOverlap = Math.min(wanted, horizon - 1);
    setOverlapText(String(cappedOverlap * stepHours));
    setSizeNote(cappedOverlap < wanted ? `The overlap became ${cappedOverlap * stepHours} h: each window has to settle at least one snapshot.` : '');
    commitSizes(horizon, cappedOverlap, { horizonHours: rollingConfig.horizonHours ?? horizon * stepHours, overlapHours: cappedOverlap * stepHours });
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
        <>
          <div className="sg-setting-divider" />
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
          {!monthMode && (<>
          <div className="rolling-input-row">
            <div className="rolling-input">
              <label className="sg-setting-label" htmlFor="rs-rolling-window">Window (hours)</label>
              <NumberDraftInput
                id="rs-rolling-window" className="sg-num-input" step={stepHours} value={rollingConfig.horizonHours ?? horizon * stepHours} onCommit={commitWindow}
              />
            </div>
            <div className="rolling-input">
              <label className="sg-setting-label" htmlFor="rs-rolling-chunks">Chunks</label>
              <input
                id="rs-rolling-chunks"
                type="number"
                min={1}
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
                max={Math.max(0, (horizon - 1) * stepHours)}
                step={stepHours}
                className="sg-num-input"
                value={overlapText}
                onChange={(e) => setOverlapText(e.target.value)}
                onBlur={(e) => commitOverlap(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
              />
            </div>
          </div>
          {sizeNote && <p role="alert" className="sg-number-note">{sizeNote}</p>}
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
          <div className="sg-setting-row">
            <div className="rolling-summary">
              {windows.length} window{windows.length === 1 ? '' : 's'} · horizon {horizon * stepHours}h ({horizon} snapshots) · step {step * stepHours}h · over {windowSnapshots} snapshots of {stepHours}h
            </div>
          </div>
          </>)}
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
          {!monthMode && <RollingTimeline
            windows={windows}
            total={windowSnapshots}
            model={model}
            snapshotStart={snapshotStart}
            snapshotWeight={weight}
            pathwayEnabled={pathwayConfig.enabled}
          />}
        </>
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
