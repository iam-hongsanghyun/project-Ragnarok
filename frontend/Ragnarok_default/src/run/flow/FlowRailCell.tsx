/** The cell of a group in the rail of the Flow: its name, its loop and what is done with the group. It stands in the row of the band of that group and has its height. */
import React from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { insertGroup, missingLoopInputs, moveGroup, renameGroup, setGroupParentLoop, toggleCollapseGroup, updateGroupLoop } from './logic/ops';
import type { FlowDefinition, FlowGroup, FlowPlan } from './logic/types';

export function FlowRailCell({ flow, group, index, plan, active, commit, onSelect, onDelete }: {
  flow: FlowDefinition;
  group: FlowGroup;
  /** The row of the grid, from 0. */
  index: number;
  plan: FlowPlan | null;
  active: boolean;
  commit: (flow: FlowDefinition) => void;
  onSelect: () => void;
  onDelete: () => void;
}) {
  const [editing, setEditing] = React.useState(false);
  const count = flow.nodes.filter((n) => n.groupId === group.id).length;
  const nested = Boolean(group.parentLoopId);
  const loopGroups = flow.groups.filter((g) => g.kind === 'loop');
  return (
    <div
      data-flow-group={group.id}
      style={{ gridRow: index + 1 }}
      aria-current={active ? 'true' : undefined}
      className={`flow-group-card${group.kind === 'loop' ? ' is-loop' : ''}${nested ? ' is-nested' : ''}${active ? ' is-active' : ''}`}
      onClick={() => onSelect()}
    >
      <div className="flow-group-top">
        <button
          type="button"
          className="flow-collapse-btn"
          aria-label={group.collapsed ? 'Expand group' : 'Collapse group'}
          onClick={(e) => {
            e.stopPropagation();
            commit(toggleCollapseGroup(flow, group.id));
          }}
        >
          {group.collapsed ? '▸' : '▾'}
        </button>
        {group.kind === 'loop' && <span className="flow-loop-tag">↻</span>}
        {editing ? (
          <input
            type="text"
            autoFocus
            className="flow-group-name"
            aria-label={`Group name ${group.name}`}
            value={group.name}
            onClick={(e) => e.stopPropagation()}
            onBlur={() => setEditing(false)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === 'Escape') setEditing(false);
            }}
            onChange={(e) => commit(renameGroup(flow, group.id, e.target.value))}
          />
        ) : (
          <span
            className="flow-group-name-text"
            title={`${group.name} (double-click to rename)`}
            onDoubleClick={(e) => {
              e.stopPropagation();
              setEditing(true);
            }}
          >
            {group.name}
          </span>
        )}
        {group.kind !== 'loop' && <span className="flow-group-count">{count}</span>}
      </div>

      {group.kind === 'loop' && group.loop && (
        <div className="flow-loop-controls" onClick={(e) => e.stopPropagation()}>
          <select
            className="flow-input flow-input--sm"
            value={group.loop.mode}
            onChange={(e) => commit(updateGroupLoop(flow, group.id, { mode: e.target.value as 'years' | 'convergence' }))}
          >
            <option value="years">Years</option>
            <option value="convergence">Convergence</option>
          </select>
          {group.loop.mode === 'years' ? (
            <input
              key={group.loop.years.join(', ')}
              type="text"
              className="flow-input flow-input--sm"
              aria-label="Loop years"
              aria-required
              placeholder="years, e.g. 2030, 2035"
              defaultValue={group.loop.years.join(', ')}
              onBlur={(e) => {
                const yrs = e.target.value.split(/[,\s]+/).map((s) => Number(s)).filter((n) => Number.isInteger(n) && n > 0);
                if (yrs.join() !== group.loop?.years.join()) commit(updateGroupLoop(flow, group.id, { years: yrs }));
              }}
            />
          ) : (
            <>
              <input
                type="text"
                className="flow-input flow-input--sm"
                aria-label="Metric that has to settle"
                aria-required
                title="Metric that has to settle: total_cost, co2_emissions, the name of any KPI of the run, or a path in its result"
                placeholder="metric, e.g. total_cost"
                value={group.loop.metric ?? ''}
                onChange={(e) => commit(updateGroupLoop(flow, group.id, { metric: e.target.value || null }))}
              />
              <select
                className="flow-input flow-input--sm"
                aria-label="What the tolerance is compared with"
                value={group.loop.measure ?? 'change'}
                onChange={(e) => commit(updateGroupLoop(flow, group.id, { measure: e.target.value as 'change' | 'value' }))}
              >
                <option value="change">its change</option>
                <option value="value">its value</option>
              </select>
              <NumberDraftInput
                min={0}
                step="any"
                className="flow-input flow-input--sm"
                aria-label="Convergence tolerance"
                aria-required
                title="Tolerance: the largest change of the metric from one pass to the next, as a share of its size"
                placeholder="tolerance"
                value={group.loop.tolerance}
                onCommit={(v) => commit(updateGroupLoop(flow, group.id, { tolerance: v }))}
              />
              <NumberDraftInput
                min={1}
                step={1}
                integer
                className="flow-input flow-input--sm"
                aria-label="Most passes"
                aria-required
                title="Most passes: the loop stops there even when the metric has not settled"
                placeholder="passes"
                value={group.loop.maxIterations}
                onCommit={(v) => commit(updateGroupLoop(flow, group.id, { maxIterations: v }))}
              />
            </>
          )}
        </div>
      )}
      {group.kind === 'loop' && group.loop && missingLoopInputs(group.loop).length > 0 && (
        <p className="sg-setting-hint">{`Needed: ${missingLoopInputs(group.loop).join(', ')}.`}</p>
      )}
      {(plan?.loops ?? []).filter((l) => l.loopId === group.id).flatMap((l) => [...(l.message ? [l.message] : []), ...(l.notes ?? [])]).map((text) => (
        <p key={text} className="sg-setting-hint">{text}</p>
      ))}

      {/* Folded, the row is as low as its name. */}
      {!group.collapsed && (
      <div className="flow-group-actions">
        <button
          type="button"
          className="flow-icon-btn"
          title="Rename group"
          onClick={(e) => { e.stopPropagation(); setEditing(true); }}
        >
          ✎
        </button>
        <button
          type="button"
          className="flow-icon-btn"
          title="A new group below this one"
          onClick={(e) => { e.stopPropagation(); commit(insertGroup(flow, index + 1, { parentLoopId: group.kind === 'loop' ? group.id : group.parentLoopId })); }}
        >
          New
        </button>
        <button
          type="button"
          className="flow-icon-btn"
          disabled={index === 0}
          title="Move group up"
          onClick={(e) => { e.stopPropagation(); commit(moveGroup(flow, group.id, -1)); }}
        >
          ↑
        </button>
        <button
          type="button"
          className="flow-icon-btn"
          disabled={index === flow.groups.length - 1}
          title="Move group down"
          onClick={(e) => { e.stopPropagation(); commit(moveGroup(flow, group.id, 1)); }}
        >
          ↓
        </button>
        {group.kind === 'group' && loopGroups.length > 0 && (
          <select
            className="flow-tiny-select"
            aria-label="Parent loop"
            value={group.parentLoopId ?? ''}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => commit(setGroupParentLoop(flow, group.id, e.target.value || null))}
          >
            <option value="">No loop</option>
            {loopGroups.map((lg) => <option key={lg.id} value={lg.id}>↻ {lg.name}</option>)}
          </select>
        )}
        <button
          type="button"
          className="flow-icon-btn is-danger"
          title="Delete group and all boxes inside it"
          onClick={(e) => { e.stopPropagation(); onDelete(); }}
        >
          ✕
        </button>
      </div>
      )}
    </div>
  );
}
