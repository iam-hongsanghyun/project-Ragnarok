/** What of a demand function is applied already, and what applying it again does: replace it, or act on top of it. */
import React from 'react';
import { getLog, type LogEntry } from 'app/log/api';
import type { WorkbookModel } from 'app/types';
import type { LogMode } from './logic/queryEdit';

export interface AppliedDemandProps {
  model: WorkbookModel;
  /** The kind of its entries in the log of demand. */
  kind: 'forecast' | 'ev_load';
  mode: LogMode;
  onMode: (mode: LogMode) => void;
}

const MODES: Array<[LogMode, string]> = [['replace', 'Replace it'], ['add', 'Apply on top of it']];

export function AppliedDemand({ model, kind, mode, onMode }: AppliedDemandProps) {
  const [applied, setApplied] = React.useState<LogEntry[]>([]);
  React.useEffect(() => {
    let live = true;
    getLog({ function: 'demand' }).then(
      ({ entries }) => { if (live) setApplied(entries.filter((entry) => entry.kind === kind && !('with' in (entry.parameters ?? {})))); },
      () => { if (live) setApplied([]); /* no model in the session yet: nothing is applied */ },
    );
    return () => { live = false; };
  }, [model, kind]);

  if (!applied.length) return <p className="sg-setting-hint">Nothing of this kind is applied. The original demand is kept (Demand, Log).</p>;
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">Applied already</label>
      {applied.map((entry) => <p key={entry.id} className="sg-setting-hint">{entry.text}</p>)}
      <div className="sg-btn-row">
        {MODES.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={mode === id} className={`tb-btn sg-solver-btn${mode === id ? '' : ' tb-btn--muted'}`} onClick={() => onMode(id)}>{label}</button>
        ))}
      </div>
      <p className="sg-setting-hint">{mode === 'replace' ? 'Computed from the original demand, without the lines above.' : 'Computed from the demand with the lines above.'}</p>
    </div>
  );
}
