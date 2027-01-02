/** The list of modules at the left of a Flow, the choice of the box that a case hangs under, and the results of cases beside each other. */
import React from 'react';
import type { FunctionMenu } from 'app/shell/tabs/types';
import type { CaseRun } from '../logic/cases';
import type { FlowModule, FlowNode, SolveChoice } from '../logic/types';

/** What a dragged module is called in the clipboard of the drag. */
export const MODULE_DRAG = 'application/x-ragnarok-module';

/** The modules under the group and the part of the menus that they stand in, in the order of the menus. */
export function byPlace(modules: FlowModule[]): { place: string; modules: FlowModule[] }[] {
  const out: { place: string; modules: FlowModule[] }[] = [];
  for (const m of modules) {
    const place = m.place.slice(0, -1).join(' > ') || m.label;
    const found = out.find((g) => g.place === place);
    if (found) found.modules.push(m); else out.push({ place, modules: [m] });
  }
  return out;
}

export function ModuleList({ modules, busy, onAdd, solveChoices, solves, onSolves }: {
  modules: FlowModule[]; busy: boolean; onAdd: (id: string) => void; solveChoices: SolveChoice[]; solves: string; onSolves: (id: string) => void;
}) {
  if (modules.length === 0) return null;
  return (
    <section className="flow-modules" aria-label="Modules">
      <span className="flow-pane-title">Modules</span>
      <p className="sg-setting-hint">Drag one onto the Flow, or press Add. It gets a case that follows the project.</p>
      <label className="flow-field">
        <span className="sg-setting-hint">The solve box below it solves</span>
        <select className="flow-input" aria-label="What the solve box below a new module solves" value={solves} onChange={(e) => onSolves(e.target.value)}>
          <option value="">What its pages solve, else the grid</option>
          {solveChoices.map((c) => <option key={c.id} value={c.id} title={c.hint}>{c.label}</option>)}
        </select>
      </label>
      {byPlace(modules).map((g) => (
        <div key={g.place} role="group" aria-label={g.place}>
          <span className="sg-setting-hint">{g.place}</span>
          {g.modules.map((m) => (
            <div key={m.id} className="flow-module" draggable data-flow-module={m.id} onDragStart={(e) => { e.dataTransfer.setData(MODULE_DRAG, m.id); e.dataTransfer.effectAllowed = 'copy'; }}>
              <span>{m.label}</span>
              {m.experimental && <span className="experimental-badge">Experimental</span>}
              <button type="button" className="flow-tiny-btn" aria-label={`Add ${m.place.join(' > ')}`} disabled={busy} onClick={() => onAdd(m.id)}>Add</button>
            </div>
          ))}
        </div>
      ))}
    </section>
  );
}

function Dialog({ title, wide = false, onClose, children }: { title: string; wide?: boolean; onClose: () => void; children: React.ReactNode }) {
  const card = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => { card.current?.focus(); }, []);
  return (
    <div className="modal-backdrop" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } }}>
      <div ref={card} className={`modal-card${wide ? ' flow-results-dialog' : ''}`} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}>
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  );
}

/** Nothing is combined by itself: the user says under which boxes it hangs. */
export function UnderDialog({ what, boxes, groupName, onChoose, onClose }: {
  what: string; boxes: FlowNode[]; groupName: (node: FlowNode) => string; onChoose: (under: string[] | 'all') => void; onClose: () => void;
}) {
  const [chosen, setChosen] = React.useState<string[]>([]);
  return (
    <Dialog title={`Where does ${what} hang?`} onClose={onClose}>
      <p className="sg-setting-hint">It is solved with what stands above it. Under several boxes, each is solved on its own.</p>
      {boxes.map((n) => (
        <label key={n.id} className="flow-check-row">
          <input type="checkbox" checked={chosen.includes(n.id)} onChange={(e) => setChosen(e.target.checked ? [...chosen, n.id] : chosen.filter((i) => i !== n.id))} /> {n.name} <span className="sg-setting-hint">{groupName(n)}</span>
        </label>
      ))}
      <div className="modal-actions">
        <button type="button" className="tb-btn tb-btn--muted" onClick={onClose}>Cancel</button>
        <button type="button" className="tb-btn" onClick={() => onChoose('all')}>Under all</button>
        <button type="button" className="run-button" disabled={chosen.length === 0} onClick={() => onChoose(chosen)}>Hang it there</button>
      </div>
    </Dialog>
  );
}

/** The stored runs of the cases, with the table that the module has for comparing runs. */
export function CaseResults({ name, runs, Results, onClose }: { name: string; runs: CaseRun[]; Results?: FunctionMenu['ComparedRuns']; onClose: () => void }) {
  const there = runs.filter((r) => r.runName);
  return (
    <Dialog title={`Results of ${name}`} wide onClose={onClose}>
      {runs.filter((r) => !r.runName).map((r, i) => <p key={i} className="sg-setting-hint">{r.label} has no result yet.</p>)}
      {there.filter((r) => r.stale).map((r, i) => <p key={i} className="sg-setting-hint" role="note">{r.label}: its inputs have changed since this run. Run the Flow again for the new result.</p>)}
      {there.length < 2 ? <p className="sg-setting-hint">Two results are needed to put them beside each other.</p>
        : Results ? <Results runs={there.map((r) => r.runName!)} /> : <p className="sg-setting-hint">This module has no table for comparing runs. They are in Results → Comparison.</p>}
      <div className="modal-actions"><button type="button" className="tb-btn" onClick={onClose}>Close</button></div>
    </Dialog>
  );
}
