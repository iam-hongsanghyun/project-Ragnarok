/**
 * Inline / drawer inspector opened when clicking any right-pane Flow box or its
 * representative value delta. Edits real numbers, overrides, side-feeds, and
 * Feedback / Carry rules directly.
 */
import React from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import type {
  AssumptionRow,
  FlowAdjustment,
  FlowCheckRule,
  FlowDefinition,
  FlowFeedbackRule,
  FlowModule,
  FlowNode,
  FlowNodeKind,
  FlowSideFeed,
} from './logic/types';

const NODE_KINDS: Array<{ value: FlowNodeKind; label: string }> = [
  { value: 'base', label: 'Base model' },
  { value: 'edit', label: 'Edit / WACC override' },
  { value: 'policy', label: 'Policy / Carbon / CO₂ cap' },
  { value: 'solve', label: 'Solve (PyPSA)' },
  { value: 'extract', label: 'Extract (dual / KPI)' },
  { value: 'feedback', label: 'Feedback / Carry (t → t+1)' },
  { value: 'evaluate', label: 'Collect & Evaluate' },
];

function numOrNull(raw: string): number | null {
  const s = raw.trim();
  if (s === '') return null;
  const v = Number(s);
  return Number.isFinite(v) ? v : null;
}

export function FlowNodeInspector({
  flow,
  node,
  assumptions = [],
  modules = [],
  onClose,
  onRename,
  onChangeKind,
  onChangeParent,
  onChangeParams,
  onChangeSideFeeds,
}: {
  flow: FlowDefinition;
  node: FlowNode;
  assumptions?: AssumptionRow[];
  /** The modules that a solve box can name as what it solves. */
  modules?: FlowModule[];
  onClose: () => void;
  onRename: (name: string) => void;
  onChangeKind: (kind: FlowNodeKind) => void;
  onChangeParent: (parentId: string | null) => void;
  onChangeParams: (params: Record<string, unknown>) => void;
  onChangeSideFeeds: (sideFeeds: FlowSideFeed[]) => void;
}) {
  const p = node.params ?? {};
  const setParam = (key: string, val: unknown) => {
    const next = { ...p };
    if (val === null || val === undefined || val === '') delete next[key];
    else next[key] = val;
    onChangeParams(next);
  };
  const bindings = (p.assumptionBindings && typeof p.assumptionBindings === 'object' && !Array.isArray(p.assumptionBindings))
    ? (p.assumptionBindings as Record<string, string>)
    : {};
  const setBinding = (targetParam: string, assumptionKey: string) => {
    const next = { ...bindings };
    if (!assumptionKey) delete next[targetParam];
    else next[targetParam] = assumptionKey;
    setParam('assumptionBindings', Object.keys(next).length > 0 ? next : null);
  };
  const amap = new Map(assumptions.map((a) => [a.key, a]));
  const renderBindingSelect = (targetParam: string, label: string) => (
    assumptions.length > 0 ? (
      <select
        className="flow-input flow-input--sm"
        aria-label={`Bind ${label} to assumption`}
        value={bindings[targetParam] ?? ''}
        onChange={(e) => setBinding(targetParam, e.target.value)}
      >
        <option value="">Manual value</option>
        {assumptions.map((a) => (
          <option key={a.key} value={a.key}>
            @{a.key} = {String(a.value)}{a.unit ? ` ${a.unit}` : ''}
          </option>
        ))}
      </select>
    ) : null
  );

  const otherNodes = flow.nodes.filter((n) => n.id !== node.id);
  const extractNodes = otherNodes.filter((n) => n.kind === 'extract' || n.kind === 'solve');
  const solveNodes = otherNodes.filter((n) => n.kind === 'solve');

  const adjustments = (Array.isArray(p.adjustments) ? p.adjustments : []) as FlowAdjustment[];
  const yearlyLoops = flow.groups.some((g) => g.loop?.mode === 'years');
  const feedbackRules = (Array.isArray(p.rules) ? p.rules : []) as FlowFeedbackRule[];
  const checks = (Array.isArray(p.checks) ? p.checks : []) as FlowCheckRule[];

  return (
    <aside className="flow-inspector" aria-label="Box editor">
      <div className="flow-inspector-head">
        <strong>Edit box</strong>
        <button type="button" className="tb-btn tb-btn--muted" onClick={onClose}>Close</button>
      </div>

      <div className="flow-field">
        <label>Box name</label>
        <input
          type="text"
          className="flow-input"
          value={node.name}
          onChange={(e) => onRename(e.target.value)}
        />
      </div>

      <div className="flow-field-row">
        <div className="flow-field">
          <label>Block type</label>
          <select
            className="flow-input"
            value={node.kind}
            onChange={(e) => onChangeKind(e.target.value as FlowNodeKind)}
          >
            {NODE_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </div>
        <div className="flow-field">
          <label>Parent branch</label>
          <select
            className="flow-input"
            value={node.parentId ?? ''}
            onChange={(e) => onChangeParent(e.target.value || null)}
          >
            <option value="">(Root — none)</option>
            {otherNodes.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
          </select>
        </div>
      </div>

      {node.kind === 'base' && (
        <div className="flow-field-row">
          <div className="flow-field">
            <label>Snapshot start</label>
            <input
              type="number"
              className="flow-input"
              placeholder="unset"
              value={p.snapshotStart === undefined ? '' : String(p.snapshotStart)}
              onChange={(e) => setParam('snapshotStart', numOrNull(e.target.value))}
            />
          </div>
          <div className="flow-field">
            <label>Snapshot end</label>
            <input
              type="number"
              className="flow-input"
              placeholder="unset"
              value={p.snapshotEnd === undefined ? '' : String(p.snapshotEnd)}
              onChange={(e) => setParam('snapshotEnd', numOrNull(e.target.value))}
            />
          </div>
          <div className="flow-field">
            <label>Step (hours)</label>
            <input
              type="number"
              step="0.5"
              className="flow-input"
              placeholder="unset"
              value={p.snapshotWeight === undefined ? '' : String(p.snapshotWeight)}
              onChange={(e) => setParam('snapshotWeight', numOrNull(e.target.value))}
            />
          </div>
        </div>
      )}

      {node.kind === 'edit' && (
        <div className="flow-section">
          <div className="flow-section-head">
            <span>Sheet / parameter overrides</span>
            <button
              type="button"
              className="tb-btn"
              onClick={() => setParam('adjustments', [
                ...adjustments,
                { sheet: '', column: '', carrier: '', op: 'set', value: '' },
              ])}
            >
              + Add override
            </button>
          </div>
          {adjustments.map((adj, idx) => (
            <div key={idx} className="flow-mini-row">
              <input
                type="text"
                className="flow-input"
                placeholder="sheet"
                value={adj.sheet}
                onChange={(e) => {
                  const next = adjustments.map((r, i) => (i === idx ? { ...r, sheet: e.target.value } : r));
                  setParam('adjustments', next);
                }}
              />
              <input
                type="text"
                className="flow-input"
                placeholder="column"
                value={adj.column}
                onChange={(e) => {
                  const next = adjustments.map((r, i) => (i === idx ? { ...r, column: e.target.value } : r));
                  setParam('adjustments', next);
                }}
              />
              <input
                type="text"
                className="flow-input"
                placeholder="carrier (optional)"
                value={adj.carrier ?? ''}
                onChange={(e) => {
                  const next = adjustments.map((r, i) => (i === idx ? { ...r, carrier: e.target.value } : r));
                  setParam('adjustments', next);
                }}
              />
              {(yearlyLoops || adj.year != null) && (
                <NumberDraftInput
                  integer
                  min={1}
                  step={1}
                  className="flow-input"
                  aria-label={`Year of override ${idx + 1}`}
                  title="Year of a yearly loop in which this override holds. Empty: in every year."
                  placeholder="every year"
                  value={adj.year}
                  onCommit={(v) => setParam('adjustments', adjustments.map((r, i) => {
                    if (i !== idx) return r;
                    const next = { ...r, year: v ?? undefined };
                    if (v === null) delete next.year;
                    return next;
                  }))}
                />
              )}
              <select
                className="flow-input"
                value={adj.op}
                onChange={(e) => {
                  const next = adjustments.map((r, i) => (i === idx ? { ...r, op: e.target.value as FlowAdjustment['op'] } : r));
                  setParam('adjustments', next);
                }}
              >
                <option value="set">=</option>
                <option value="multiply">×</option>
                <option value="add">+</option>
              </select>
              <input
                type="number"
                step="any"
                className="flow-input"
                disabled={Boolean(adj.assumptionKey)}
                placeholder={adj.assumptionKey ? `@${adj.assumptionKey}` : 'value'}
                value={adj.assumptionKey && amap.has(adj.assumptionKey) ? String(amap.get(adj.assumptionKey)?.value ?? '') : adj.value}
                onChange={(e) => {
                  const next = adjustments.map((r, i) => (i === idx ? { ...r, value: numOrNull(e.target.value) ?? '' } : r));
                  setParam('adjustments', next);
                }}
              />
              {assumptions.length > 0 && (
                <select
                  className="flow-input flow-input--sm"
                  aria-label={`Assumption for override ${idx + 1}`}
                  value={adj.assumptionKey ?? ''}
                  onChange={(e) => {
                    const key = e.target.value;
                    const next = adjustments.map((r, i) => {
                      if (i !== idx) return r;
                      if (!key) {
                        const rest = { ...r };
                        delete rest.assumptionKey;
                        return rest;
                      }
                      return { ...r, assumptionKey: key };
                    });
                    setParam('adjustments', next);
                  }}
                >
                  <option value="">Manual</option>
                  {assumptions.map((a) => (
                    <option key={a.key} value={a.key}>@{a.key} ({String(a.value)})</option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="tb-btn tb-btn--muted"
                onClick={() => setParam('adjustments', adjustments.filter((_, i) => i !== idx))}
              >
                ✕
              </button>
            </div>
          ))}
        </div>
      )}

      {node.kind === 'policy' && (
        <div className="flow-section">
          <div className="flow-field-row">
            <div className="flow-field">
              <label>Carbon price</label>
              <input
                type="number"
                step="any"
                className="flow-input"
                disabled={Boolean(bindings.carbonPrice)}
                placeholder={bindings.carbonPrice ? `@${bindings.carbonPrice}` : 'unset'}
                value={p.carbonPrice === undefined ? '' : String(p.carbonPrice)}
                onChange={(e) => setParam('carbonPrice', numOrNull(e.target.value))}
              />
              {renderBindingSelect('carbonPrice', 'carbon price')}
            </div>
            <div className="flow-field">
              <label>CO₂ cap (tCO₂)</label>
              <input
                type="number"
                step="any"
                className="flow-input"
                disabled={Boolean(bindings.co2Cap)}
                placeholder={bindings.co2Cap ? `@${bindings.co2Cap}` : 'unset'}
                value={p.co2Cap === undefined ? '' : String(p.co2Cap)}
                onChange={(e) => setParam('co2Cap', numOrNull(e.target.value))}
              />
              {renderBindingSelect('co2Cap', 'CO2 cap')}
            </div>
            <div className="flow-field">
              <label>Discount rate</label>
              <input
                type="number"
                step="0.001"
                className="flow-input"
                disabled={Boolean(bindings.discountRate)}
                placeholder={bindings.discountRate ? `@${bindings.discountRate}` : 'unset'}
                value={p.discountRate === undefined ? '' : String(p.discountRate)}
                onChange={(e) => setParam('discountRate', numOrNull(e.target.value))}
              />
              {renderBindingSelect('discountRate', 'discount rate')}
            </div>
          </div>
          <label className="flow-check-row">
            <input
              type="checkbox"
              checked={Boolean(p.disableCo2Cap)}
              onChange={(e) => setParam('disableCo2Cap', e.target.checked || null)}
            />
            Disable inherited CO₂ cap on this branch
          </label>
          <div className="flow-field">
            <label>Custom DSL constraint</label>
            <textarea
              className="flow-input"
              rows={2}
              placeholder='e.g. cf("wind") <= 0.5'
              value={String(p.customDsl ?? '')}
              onChange={(e) => setParam('customDsl', e.target.value)}
            />
          </div>
        </div>
      )}

      {node.kind === 'solve' && (
        <div className="flow-section">
          <div className="flow-field">
            <label>Solves</label>
            <select className="flow-input" aria-label="Solves" value={String(p.solves ?? '')} onChange={(e) => setParam('solves', e.target.value)}>
              <option value="">What the project has switched on</option>
              {p.solves && !modules.some((m) => m.solves === p.solves) ? <option value={String(p.solves)}>{String(p.solves)}</option> : null}
              {modules.filter((m) => m.solves).map((m) => <option key={m.id} value={m.solves!}>{m.solvesLabel ?? m.label}</option>)}
            </select>
          </div>
          <label className="flow-check-row">
            <input
              type="checkbox"
              checked={Boolean(p.dryRun)}
              onChange={(e) => setParam('dryRun', e.target.checked || null)}
            />
            Dry run (build & validate without queueing solve)
          </label>
          <div className="flow-field">
            <label>Assumption binding (optional)</label>
            {renderBindingSelect('loadSheddingCost', 'load shedding cost') ?? (
              <span style={{ fontSize: 11, color: 'var(--muted, #64748b)' }}>
                Add rows in the Assumptions panel to bind solver options.
              </span>
            )}
          </div>
        </div>
      )}

      {node.kind === 'extract' && (
        <div className="flow-section">
          <div className="flow-field-row">
            <div className="flow-field">
              <label>Source metric</label>
              <select
                className="flow-input"
                value={String(p.source ?? '')}
                onChange={(e) => setParam('source', e.target.value)}
              >
                <option value="">Choose a metric</option>
                <option value="annual_budgets.dual">CO₂ cap marginal price (annual_budgets.dual)</option>
                <option value="total_cost">Total system cost</option>
                <option value="co2_emissions">CO₂ emissions</option>
                <option value="kpi">Named KPI</option>
                <option value="run">Name of the run</option>
              </select>
            </div>
            <div className="flow-field">
              <label>Variable name</label>
              <input
                type="text"
                className="flow-input"
                placeholder="e.g. common_carbon_price"
                value={String(p.targetVar ?? '')}
                onChange={(e) => setParam('targetVar', e.target.value)}
              />
            </div>
            {p.source === 'kpi' && (
              <div className="flow-field">
                <label>KPI name</label>
                <input
                  type="text"
                  className="flow-input"
                  aria-label="KPI name"
                  value={String(p.metric ?? '')}
                  onChange={(e) => setParam('metric', e.target.value)}
                />
              </div>
            )}
          </div>
          <div className="flow-field-row">
            <div className="flow-field">
              <label>Multiplier</label>
              <input
                type="number"
                step="any"
                className="flow-input"
                value={p.multiplier === undefined ? '1' : String(p.multiplier)}
                onChange={(e) => setParam('multiplier', numOrNull(e.target.value) ?? 1)}
              />
            </div>
            <div className="flow-field">
              <label>Offset (+ baseline)</label>
              <input
                type="number"
                step="any"
                className="flow-input"
                value={p.offset === undefined ? '0' : String(p.offset)}
                onChange={(e) => setParam('offset', numOrNull(e.target.value) ?? 0)}
              />
            </div>
          </div>
        </div>
      )}

      {node.kind === 'feedback' && (
        <div className="flow-section">
          <div className="flow-section-head">
            <span>Carry from year t → t+1</span>
            <button
              type="button"
              className="tb-btn"
              onClick={() => setParam('rules', [
                ...feedbackRules,
                { from: '', to: '', damping: 1.0, offset: 0 },
              ])}
            >
              + Add carry rule
            </button>
          </div>
          {feedbackRules.map((rule, idx) => (
            <div key={idx} className="flow-mini-row">
              <input
                type="text"
                className="flow-input"
                placeholder="from (e.g. p_nom_opt)"
                value={rule.from}
                onChange={(e) => setParam('rules', feedbackRules.map((r, i) => (i === idx ? { ...r, from: e.target.value } : r)))}
              />
              <input
                type="text"
                className="flow-input"
                placeholder="to (e.g. p_nom)"
                value={rule.to}
                onChange={(e) => setParam('rules', feedbackRules.map((r, i) => (i === idx ? { ...r, to: e.target.value } : r)))}
              />
              <input
                type="number"
                step="0.05"
                className="flow-input"
                title="Damping factor ψ (1 or empty = full pass-through)"
                placeholder="1"
                value={rule.damping ?? ''}
                onChange={(e) => setParam('rules', feedbackRules.map((r, i) => (i === idx ? { ...r, damping: numOrNull(e.target.value) ?? undefined } : r)))}
              />
              <button
                type="button"
                className="tb-btn tb-btn--muted"
                onClick={() => setParam('rules', feedbackRules.filter((_, i) => i !== idx))}
              >
                ✕
              </button>
            </div>
          ))}
          <div className="flow-field">
            <label>Solve box that takes it (empty = the one above)</label>
            <select className="flow-input" aria-label="Solve box that takes it" value={String(p.toNodeId ?? '')} onChange={(e) => setParam('toNodeId', e.target.value || undefined)}>
              <option value="">The one above</option>
              {flow.nodes.filter((n) => n.kind === 'solve' && n.groupId === node.groupId).map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
            </select>
          </div>
        </div>
      )}

      {node.kind === 'evaluate' && (
        <div className="flow-section">
          <div className="flow-field-row">
            <div className="flow-field">
              <label>Social WACC (re-annuitise)</label>
              <input
                type="number"
                step="0.001"
                className="flow-input"
                disabled={Boolean(bindings.socialWacc)}
                placeholder={bindings.socialWacc ? `@${bindings.socialWacc}` : 'unset'}
                value={p.socialWacc === undefined ? '' : String(p.socialWacc)}
                onChange={(e) => setParam('socialWacc', numOrNull(e.target.value))}
              />
              {renderBindingSelect('socialWacc', 'social WACC')}
            </div>
            <div className="flow-field">
              <label>Carbon valuation price</label>
              <input
                type="number"
                step="any"
                className="flow-input"
                disabled={Boolean(bindings.carbonValuationPrice)}
                placeholder={bindings.carbonValuationPrice ? `@${bindings.carbonValuationPrice}` : 'unset or side-feed'}
                value={p.carbonValuationPrice === undefined ? '' : String(p.carbonValuationPrice)}
                onChange={(e) => setParam('carbonValuationPrice', numOrNull(e.target.value))}
              />
              {renderBindingSelect('carbonValuationPrice', 'carbon valuation price')}
            </div>
          </div>
          <div className="flow-field">
            <label>Collected solve boxes</label>
            <div className="flow-check-grid">
              {solveNodes.map((sn) => {
                const selected = Array.isArray(p.sourceNodeIds) ? (p.sourceNodeIds as string[]).includes(sn.id) : false;
                return (
                  <label key={sn.id} className="flow-check-row">
                    <input
                      type="checkbox"
                      checked={selected}
                      onChange={(e) => {
                        const cur = Array.isArray(p.sourceNodeIds) ? (p.sourceNodeIds as string[]).filter((x) => solveNodes.some((s) => s.id === x)) : [];
                        const next = e.target.checked ? Array.from(new Set([...cur, sn.id])) : cur.filter((x) => x !== sn.id);
                        setParam('sourceNodeIds', next);
                      }}
                    />
                    {sn.name}
                  </label>
                );
              })}
            </div>
          </div>
          <div className="flow-section-head">
            <span>Automated checks ({checks.length})</span>
            <button
              type="button"
              className="tb-btn"
              onClick={() => setParam('checks', [...checks, { kind: '' }])}
            >
              + Add check
            </button>
          </div>
          {checks.map((chk, idx) => (
            <div key={idx} className="flow-mini-row">
              <select
                className="flow-input"
                value={chk.kind}
                onChange={(e) => setParam('checks', checks.map((c, i) => (i === idx ? { ...c, kind: e.target.value as FlowCheckRule['kind'] } : c)))}
              >
                <option value="">Choose a check</option>
                <option value="optimal">Solved / optimal</option>
                <option value="zero_unserved">Zero unserved energy</option>
                <option value="max_emissions">Max CO₂ emissions</option>
              </select>
              {chk.kind === 'max_emissions' && (
                <input
                  type="number"
                  className="flow-input"
                  placeholder="limit (t)"
                  value={chk.limit ?? ''}
                  onChange={(e) => setParam('checks', checks.map((c, i) => (i === idx ? { ...c, limit: numOrNull(e.target.value) ?? undefined } : c)))}
                />
              )}
              <button
                type="button"
                className="tb-btn tb-btn--muted"
                onClick={() => setParam('checks', checks.filter((_, i) => i !== idx))}
              >
                ✕
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Dashed side-feed value references */}
      <div className="flow-section">
        <div className="flow-section-head">
          <span>Dashed value references (side-feeds)</span>
          <button
            type="button"
            className="tb-btn"
            disabled={extractNodes.length === 0}
            onClick={() => onChangeSideFeeds([
              ...node.sideFeeds,
              {
                fromNodeId: extractNodes[0]?.id ?? '',
                varName: String(extractNodes[0]?.params?.targetVar ?? ''),
                targetParam: node.kind === 'evaluate' ? 'carbonValuationPrice' : 'carbonPrice',
                offset: 0,
                multiplier: 1,
              },
            ])}
          >
            + Add reference
          </button>
        </div>
        {node.sideFeeds.map((sf, idx) => (
          <div key={idx} className="flow-mini-row">
            <select
              className="flow-input"
              value={sf.fromNodeId}
              onChange={(e) => onChangeSideFeeds(node.sideFeeds.map((r, i) => (i === idx ? { ...r, fromNodeId: e.target.value } : r)))}
            >
              {extractNodes.map((en) => <option key={en.id} value={en.id}>{en.name}</option>)}
            </select>
            <input
              type="text"
              className="flow-input"
              placeholder="varName"
              value={sf.varName}
              onChange={(e) => onChangeSideFeeds(node.sideFeeds.map((r, i) => (i === idx ? { ...r, varName: e.target.value } : r)))}
            />
            <input
              type="text"
              className="flow-input"
              placeholder="targetParam"
              value={sf.targetParam}
              onChange={(e) => onChangeSideFeeds(node.sideFeeds.map((r, i) => (i === idx ? { ...r, targetParam: e.target.value } : r)))}
            />
            <button
              type="button"
              className="tb-btn tb-btn--muted"
              onClick={() => onChangeSideFeeds(node.sideFeeds.filter((_, i) => i !== idx))}
            >
              ✕
            </button>
          </div>
        ))}
      </div>
    </aside>
  );
}
