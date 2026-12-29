/**
 * What each company decides by (`RAGNAROK_SimRules`) and the values its rule asks for (`RAGNAROK_SimRuleValues`). The rules, what they ask and what is
 * missing come from the connected power pack and the user's own rule documents; an actor's row wins over its type's.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { getMagoCapability, MAGO_DISABLED_TOOLTIP, magoStatusSummary } from 'app/project_settings/logic/magoCapability';
import { getCompanyRules, type Asked, type CompanyRules, type Rule } from '../rules/market_rules/api';
import { Cell, isNumber } from '../rules/market_rules/Cell';
import { OtherRows } from '../rules/market_rules/MarketRulesCard';
import {
  ACTORS, addValue, chooseRule, DOCUMENTS, isOn, placed, removeRows, ruleRow, RULES, rowsOf, setCell, switchRule, text, valueRows, VALUES,
  type OnEdit, type Placed, type Sheets,
} from '../rules/market_rules/ruleEdits';

const cap = (word: string) => (word[0].toUpperCase() + word.slice(1)).replace(/_/g, ' ');
const STAGE: Record<string, string> = { LT: 'every year', MT: 'every month', ST: 'every day' };
const amount = (p: Placed) => [text(p.row.value) || 'not stated', text(p.row.unit)].filter((w) => w && w !== '-').join(' ');

interface Props { model: Sheets; onEdit: OnEdit }
export const LtRulesCard = (props: Props) => <CompanyRulesCard {...props} only="LT" />;
export const MtRulesCard = (props: Props) => <CompanyRulesCard {...props} only="MT" />;
export const StRulesCard = (props: Props) => <CompanyRulesCard {...props} only="ST" />;

/** `only`: the decisions of one stage. What is missing and rows that fit nothing are of all of them, so none is hidden with a stage. */
export function CompanyRulesCard({ model, onEdit, only }: Props & { only?: string }) {
  const mago = getMagoCapability();
  const actorRows = rowsOf(model, ACTORS);
  const rules = rowsOf(model, RULES);
  const values = rowsOf(model, VALUES);
  const documents = rowsOf(model, DOCUMENTS);
  const [chosen, setChosen] = usePersistedState<string>('ui:market:rules-for', '');
  const [said, setSaid] = React.useState<CompanyRules | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    getCompanyRules({ [ACTORS]: actorRows, [RULES]: rules, [VALUES]: values, [DOCUMENTS]: documents })
      .then((found) => { if (live) { setSaid(found); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [actorRows, rules, values, documents]);

  const kinds = new Map(actorRows.map((r) => [text(r.actor), text(r.type)] as const).filter(([actor]) => actor));
  const types = Array.from(new Set(Array.from(kinds.values()).filter(Boolean)));
  const everyone = new Set([...types, ...Array.from(kinds.keys())]);
  const whom = everyone.has(chosen) ? chosen : types[0] ?? Array.from(kinds.keys())[0] ?? '';

  if (!said) return error ? <p className="msim-error" role="alert">{error}</p> : <p className="msim-note">Reading the rules.</p>;
  const type = kinds.get(whom) ?? '';
  const offered = (decision: string) => said.rules.filter((r) => r.decision === decision);
  const stated = (stage: string, decision: string) => rules.some((r) => text(r.stage) === stage && text(r.decision) === decision);
  const shown = said.decisions.filter((d) => offered(d.decision).length > 0 || stated(d.stage, d.decision));
  const without = said.decisions.filter((d) => !shown.includes(d));
  const strayRules = placed(rules, (r) => !everyone.has(text(r.applies_to)) || !said.decisions.some((d) => d.stage === text(r.stage) && d.decision === text(r.decision)));
  const strayValues = placed(values, (r) => !everyone.has(text(r.applies_to)) || !shown.some((d) => d.decision === text(r.decision)));
  const here = (d: { stage: string }) => !only || d.stage === only;
  const held = Array.from(kinds).flatMap(([actor, kind]) => said.decisions.filter(here).flatMap(({ stage, decision }) => {
    const own = ruleRow(rules, actor, stage, decision);
    const row = own ?? (kind ? ruleRow(rules, kind, stage, decision) : undefined);
    return row ? [{ actor, stage, decision, row: row.row, by: own ? 'its own row' : `type ${kind}` }] : [];
  }));

  return (
    <>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {!said.connected && (
        <p className="msim-warning mago-disabled-banner" role="status" title={MAGO_DISABLED_TOOLTIP}>
          The rules cannot be listed: {said.why} ({magoStatusSummary(mago)}) What the project states is shown below.
        </p>
      )}
      {said.missing.length > 0 && (
        <div role="status" aria-label="Missing values"><p className="msim-warning">Still to be stated:</p><ul className="msim-list">{said.missing.map((m) => <li key={m}>{m}</li>)}</ul></div>
      )}
      {everyone.size === 0 && <p className="msim-note">There are no actors yet: {ACTORS} has no rows.</p>}
      {held.length > 0 && (
        <table className="msim-table" aria-label="Rules that hold">
          <thead><tr><th>Actor</th><th>Decision</th><th>Rule</th><th>Stated by</th><th>On</th></tr></thead>
          <tbody>
            {held.map((h) => (
              <tr key={`${h.actor}/${h.stage}/${h.decision}`}>
                <td><button type="button" className="msim-link" onClick={() => setChosen(h.actor)}>{h.actor}</button></td>
                <td>{cap(h.decision)} ({h.stage})</td><td>{text(h.row.rule) || 'not stated'}</td><td>{h.by}</td><td>{isOn(h.row) ? 'yes' : 'no'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {whom && (
        <label className="msim-field"><span>Rules for</span>
          <select aria-label="Rules for" value={whom} onChange={(e) => setChosen(e.target.value)}>
            <optgroup label="Types">{types.map((t) => <option key={t} value={t}>{t}</option>)}</optgroup>
            <optgroup label="Actors">{Array.from(kinds).map(([a, k]) => <option key={a} value={a}>{k ? `${a} (${k})` : a}</option>)}</optgroup>
          </select>
        </label>
      )}
      {whom && shown.filter(here).map((d) => (
        <Decision key={`${whom}/${d.stage}/${d.decision}`} {...d} whom={whom} type={type === whom ? '' : type} offered={offered(d.decision)} model={model} onEdit={onEdit} />
      ))}
      {said.connected && without.some(here) && <p className="msim-note">No rule is offered for: {without.filter(here).map((d) => `${cap(d.decision).toLowerCase()} (${d.stage})`).join(', ')}.</p>}
      {strayRules.length > 0 && <OtherRows note={`Rows of ${RULES} for no actor, type or decision there is.`} rows={strayRules} columns={['applies_to', 'stage', 'decision', 'rule']} onRemove={(at) => onEdit(RULES, removeRows([at]))} />}
      {strayValues.length > 0 && <OtherRows note={`Rows of ${VALUES} for no actor, type or decision there is.`} rows={strayValues} columns={['applies_to', 'decision', 'name', 'value', 'unit']} onRemove={(at) => onEdit(VALUES, removeRows([at]))} />}
    </>
  );
}

function Decision({ stage, decision, whom, type, offered, model, onEdit }: {
  stage: string; decision: string; whom: string; type: string; offered: Rule[]; model: Sheets; onEdit: OnEdit;
}) {
  const rows = rowsOf(model, RULES);
  const values = rowsOf(model, VALUES);
  const own = ruleRow(rows, whom, stage, decision);
  const ofType = type ? ruleRow(rows, type, stage, decision) : undefined;
  const holds = own ?? ofType;
  const name = text(holds?.row.rule);
  const rule = offered.find((r) => r.rule === name);
  const now = text(own?.row.rule);
  const label = `${cap(decision)} of ${whom}`;
  const left = placed(values, (r) => text(r.applies_to) === whom && text(r.decision) === decision
    && !rule?.values.some((a) => (a.many ? text(r.name).startsWith(`${a.name}/`) : text(r.name) === a.name)));
  return (
    <div className="msim-decision" role="group" aria-label={label}>
      <h5 className="msim-sub">{cap(decision)} <span className="msim-note">{stage}, {STAGE[stage] ?? ''}</span></h5>
      <div className="msim-row">
        <label className="msim-field"><span>Rule</span>
          <select
            aria-label={`Rule: ${label}`} value={now}
            onChange={(e) => {
              if (e.target.value) void onEdit(RULES, chooseRule(rows, whom, stage, decision, e.target.value, ofType?.row));
              else if (own) void onEdit(RULES, removeRows([own.at]));
            }}
          >
            <option value="">{ofType ? `As its type: ${text(ofType.row.rule) || 'not stated'}` : 'No rule'}</option>
            {now && !offered.some((r) => r.rule === now) && <option value={now}>{now} (not offered)</option>}
            {offered.map((r) => <option key={r.rule} value={r.rule}>{r.source === 'pack' ? r.rule : `${r.rule} (your own)`}</option>)}
          </select>
        </label>
        {holds && (
          <>
            <label className="msim-check"><input type="checkbox" aria-label={`On: ${label}`} checked={isOn(holds.row)} onChange={(e) => onEdit(RULES, switchRule(rows, whom, stage, decision, e.target.checked, ofType?.row))} />On</label>
            {own
              ? <label className="msim-field"><span>Order</span><Cell label={`Order: ${label}`} value={text(own.row.order)} check={isNumber(true)} className="msim-number" onCommit={(v) => onEdit(RULES, setCell(own.at, 'order', v === '' ? null : Number(v)))} /></label>
              : text(ofType?.row.order) && <span className="msim-note">Order {text(ofType?.row.order)}</span>}
            <span className="msim-note">{own ? (type ? 'Its own row' : 'Row of this name') : `Row of type ${type}`}</span>
          </>
        )}
      </div>
      {rule && <p className="msim-note">{rule.about}</p>}
      {(rule && rule.values.length > 0) || left.length > 0 ? (
        <table className="msim-table">
          <thead><tr><th>Value</th><th>Number</th><th>Unit</th><th>Source</th><th /></tr></thead>
          <tbody>
            {rule?.values.map((ask) => <Value key={ask.name} ask={ask} whom={whom} type={type} decision={decision} model={model} onEdit={onEdit} />)}
            {left.map((p, i) => (
              <ValueRow key={p.at} at={p} label={`${text(p.row.name)}: ${label}`} units={[]} onEdit={onEdit}
                about={<><strong>{text(p.row.name)}</strong>{i === 0 && <div className="msim-note">{rule ? `${name} does not ask for this.` : 'No rule here says what this is for.'}</div>}</>} />
            ))}
          </tbody>
        </table>
      ) : rule && <p className="msim-note">It asks for no values.</p>}
      {rule && rule.reads.length > 0 && <p className="msim-note">Reads: {Array.from(new Set(rule.reads.map((r) => r.name))).join(', ')}.</p>}
    </div>
  );
}

/** A value a rule asks for: the rows of this name, what its type gives where it has none, and a field for one more. */
function Value({ ask, whom, type, decision, model, onEdit }: { ask: Asked; whom: string; type: string; decision: string; model: Sheets; onEdit: OnEdit }) {
  const values = rowsOf(model, VALUES);
  const own = valueRows(values, whom, decision, ask);
  const ofType = type && own.length === 0 ? valueRows(values, type, decision, ask) : [];
  const [unit, setUnit] = React.useState(ask.unit.length === 1 ? ask.unit[0] : '');
  const label = `${ask.name}: ${cap(decision)} of ${whom}`;
  const more = own.length === 0 || ask.many;
  const about = (
    <td rowSpan={own.length + (more ? 1 : 0)}>
      <strong>{ask.name}</strong>{ask.many && ' (list)'}
      <div className="msim-note">{ask.about}</div>
      {ofType.length > 0 && <div className="msim-note">From type {type}: {ofType.map(amount).join(', ')}. {ask.many ? 'A list of its own takes the place of all of it.' : 'A value of its own takes its place.'}</div>}
    </td>
  );
  return (
    <>
      {own.map((p, i) => (
        <ValueRow key={p.at} at={p} label={ask.many ? `${text(p.row.name)}: ${cap(decision)} of ${whom}` : label} units={ask.unit} onEdit={onEdit} cell={i === 0 ? about : null} />
      ))}
      {more && (
        <tr>
          {own.length === 0 && about}
          <td>
            <Cell label={ask.many ? `Add to ${label}` : label} value="" className="msim-number"
              check={(v) => (v !== '' && !unit.trim() ? `State the unit first: ${ask.unit.join(' or ')}` : isNumber()(v))}
              onCommit={(v) => onEdit(VALUES, addValue(values, whom, decision, ask, Number(v), unit.trim()))} />
          </td>
          <td><Cell label={`Unit of a new ${label}`} value={unit} options={ask.unit} onCommit={setUnit} className="msim-short" /></td>
          <td colSpan={2} className="msim-note">{own.length > 0 ? 'One more' : ofType.length > 0 ? 'Its type’s holds' : 'Not stated'}</td>
        </tr>
      )}
    </>
  );
}

/** One row of the values, with its cells to edit. `cell`: the first cell where rows share it (`null`: a row above has it). */
function ValueRow({ at, label, units, about, cell, onEdit }: {
  at: Placed; label: string; units: string[]; about?: React.ReactNode; cell?: React.ReactNode; onEdit: OnEdit;
}) {
  const set = (column: string) => (v: string) => onEdit(VALUES, setCell(at.at, column, v));
  return (
    <tr>
      {cell === undefined ? <td>{about}</td> : cell}
      <td><Cell label={label} value={text(at.row.value)} className="msim-number" check={isNumber(true)} onCommit={(v) => onEdit(VALUES, setCell(at.at, 'value', v === '' ? null : Number(v)))} />{text(at.row.value) === '' && <div className="msim-note">Not stated</div>}</td>
      <td><Cell label={`Unit of ${label}`} value={text(at.row.unit)} options={units} onCommit={set('unit')} className="msim-short" /></td>
      <td><Cell label={`Source of ${label}`} value={text(at.row.source)} onCommit={set('source')} /></td>
      <td className="msim-actions"><button type="button" className="ghost-button sm" aria-label={`Remove ${label}`} onClick={() => onEdit(VALUES, removeRows([at.at]))}>Remove</button></td>
    </tr>
  );
}
