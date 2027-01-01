/**
 * Compose — the chain as cards: one per stage in running order with its kind and own settings, the links between them, and
 * the templates. Kinds, settings, methods and templates come from the backend, so a later kind needs no new screen. The
 * backend also checks every change, and each problem is shown at the card or link it belongs to.
 */
import React from 'react';
import {
  chainOfTemplate, checkChain, type ChainDefinition, type ChainLink, type ChainProblem, type ChainSeen, type ChainSettings, type ChainStage, type ChainTables,
  type SettingValue, type StageSetting,
} from 'market/structure/stages/chain/api';
import { SWITCHED_OFF, useExperimentalSwitch } from 'app/project_settings/ExperimentalSwitch';
import { addStage, changeKind, moveStage, possibleLinks, sameLink, withLink, withoutStages, withSetting } from './composition';
import { NumberField, TextField } from './fields';

/** The backend's check of the chain on the screen, again after every change. */
export function useChainCheck(definition: ChainDefinition): { seen: ChainSeen | null; failed: string | null } {
  const [state, setState] = React.useState<{ seen: ChainSeen | null; failed: string | null }>({ seen: null, failed: null });
  const on = useExperimentalSwitch();
  React.useEffect(() => {
    if (!on) { setState({ seen: null, failed: SWITCHED_OFF }); return undefined; }
    let live = true;
    checkChain(definition).then(
      (seen) => { if (live) setState({ seen, failed: null }); },
      (e: Error) => { if (live) setState({ seen: null, failed: e.message }); },
    );
    return () => { live = false; };
  }, [definition, on]);
  return state;
}

function Problems({ problems }: { problems: ChainProblem[] }) {
  return <>{problems.map((p) => <p key={p.message} className="chain-error" role="alert">{p.message}</p>)}</>;
}

function StageField({ stage, spec, stated, onChange }: {
  stage: ChainStage;
  spec: StageSetting;
  stated: ChainSettings;
  onChange: (value: SettingValue | null) => void;
}) {
  const own = stage.settings?.[spec.key] ?? null;
  const label = `${stage.id}: ${spec.label}`;
  const project = stated[spec.key] ?? spec.startingValue;
  const fallback = project === null ? 'run setting' : `${project} (setting)`;
  return (
    <label className="chain-field" title={spec.meaning}>
      <span>{spec.label}{spec.unit && ` (${spec.unit})`}</span>
      {spec.choices.length
        ? (
          <select aria-label={label} value={own === null ? '' : String(own)} onChange={(e) => onChange(e.target.value || null)}>
            <option value="">{project === null ? 'As the run settings' : `As the setting (${project})`}</option>
            {spec.choices.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        )
        : spec.text
          ? <TextField label={label} value={own} placeholder={fallback} onCommit={onChange} />
          : <NumberField label={label} value={own} bounds={spec} placeholder={fallback} onCommit={onChange} />}
    </label>
  );
}

function StageCard({ stage, first, last, tables, stated, problems, onKind, onMove, onRemove, onSetting }: {
  stage: ChainStage;
  first: boolean;
  last: boolean;
  tables: ChainTables;
  stated: ChainSettings;
  problems: ChainProblem[];
  onKind: (kind: string) => void;
  onMove: (by: -1 | 1) => void;
  onRemove: () => void;
  onSetting: (key: string, value: SettingValue | null) => void;
}) {
  const kind = tables.kinds.find((k) => k.kind === stage.kind);
  const own = stage.settings ?? {};
  const specs = kind?.settings ?? [];
  const used = specs.filter((s) => {
    if (s.key in own || !s.onlyWith) return true;
    const [key, value] = s.onlyWith;
    return (own[key] ?? stated[key] ?? specs.find((x) => x.key === key)?.startingValue) === value;
  });
  const stating = specs.filter((s) => s.key in own);
  return (
    <div className={`chain-card${problems.length ? ' is-wrong' : ''}`} role="group" aria-label={`Stage ${stage.id}`}>
      <div className="chain-card-head">
        <strong>{stage.id}</strong>
        <select aria-label={`Kind of ${stage.id}`} value={stage.kind} onChange={(e) => onKind(e.target.value)}>
          {!kind && <option value={stage.kind}>{stage.kind}</option>}
          {tables.kinds.map((k) => <option key={k.kind} value={k.kind}>{k.label} ({k.kind})</option>)}
        </select>
      </div>
      {kind && <p className="chain-note">{kind.meaning}</p>}
      <Problems problems={problems} />
      {stating.length > 0 && <p className="chain-note">{stating.map((s) => `${s.label}: ${own[s.key]}${s.unit && ` ${s.unit}`}`).join('. ')}.</p>}
      {used.length > 0 && (
        <details>
          <summary>Settings of this stage</summary>
          {used.map((s) => <StageField key={s.key} stage={stage} spec={s} stated={stated} onChange={(v) => onSetting(s.key, v)} />)}
        </details>
      )}
      <div className="chain-row">
        <button type="button" className="ghost-button sm" aria-label={`Run ${stage.id} earlier`} disabled={first} onClick={() => onMove(-1)}>Earlier</button>
        <button type="button" className="ghost-button sm" aria-label={`Run ${stage.id} later`} disabled={last} onClick={() => onMove(1)}>Later</button>
        <button type="button" className="ghost-button sm" aria-label={`Remove ${stage.id}`} onClick={onRemove}>Remove</button>
      </div>
    </div>
  );
}

function LinkRow({ at, link, label, methods, method, band, problems, onChange }: {
  at: ChainLink;
  /** Null = it does not pass. */
  link: ChainLink | null;
  label: string;
  methods: string[];
  method: string;
  band: string;
  problems: ChainProblem[];
  onChange: (link: ChainLink | null) => void;
}) {
  const name = `${label}, ${at.from} to ${at.to}`;
  return (
    <tr>
      <td>
        <label><input type="checkbox" aria-label={`Pass: ${name}`} checked={!!link} onChange={(e) => onChange(e.target.checked ? at : null)} /> {label}</label>
        <Problems problems={problems} />
      </td>
      <td>{at.from} to {at.to}</td>
      <td>
        {link
          ? (
            <select aria-label={`Chain method: ${name}`} value={link.method ?? ''}
              onChange={(e) => onChange(e.target.value ? { ...at, method: e.target.value } : at)}>
              <option value="">As the setting ({method})</option>
              {methods.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          )
          : <span className="chain-muted">does not pass</span>}
      </td>
      <td>
        {link && (link.method ?? method) === 'target' && (
          <NumberField label={`Chain band: ${name}`} value={link.band ?? null} bounds={{ min: 0, below: 1 }} placeholder={`${band} (setting)`}
            onCommit={(v) => {
              const { band: _b, ...rest } = link;
              onChange(v === null ? rest : { ...rest, band: v });
            }} />
        )}
      </td>
    </tr>
  );
}

export function Compose({ definition, onDefinition, tables, seen, failed, stated, method, band, busy }: {
  definition: ChainDefinition;
  onDefinition: (definition: ChainDefinition) => void;
  tables: ChainTables;
  seen: ChainSeen | null;
  /** Why the check itself did not work. */
  failed: string | null;
  /** The project's chain settings, for what a stage leaves out. */
  stated: ChainSettings;
  /** The module settings a link without its own method or band uses. */
  method: string;
  band: string;
  busy: boolean;
}) {
  const [refused, setRefused] = React.useState<string | null>(null);
  const { stages, links } = definition;
  const problems = seen?.problems ?? [];
  const ofLink = (l: ChainLink) => problems.filter((p) => p.link && p.link.from === l.from && p.link.to === l.to && p.link.quantity === l.quantity);
  const possible = possibleLinks(stages, tables);
  const automatic = tables.links.filter((l) => l.automatic);
  // Written by hand or by an agent, and nothing these stages can pass: shown, so that it can be removed.
  const strays = links.filter((l) => !possible.some((p) => sameLink(p, l)) && (!automatic.some((a) => a.quantity === l.quantity) || ofLink(l).length > 0));
  const general = problems.filter((p) => (p.link ? ![...possible, ...strays].some((l) => ofLink(l).includes(p)) : !stages.some((s) => s.id === p.stage)));
  const labelOf = (quantity: string) => tables.links.find((l) => l.quantity === quantity)?.label ?? quantity;
  const template = tables.templates.find((t) => t.id === seen?.template);
  const choose = (id: string) => {
    setRefused(null);
    chainOfTemplate(id).then((made) => onDefinition(made.definition), (e: Error) => setRefused(e.message));
  };

  return (
    <>
      <div className="chain-row">
        <label className="chain-field">
          <span>Template</span>
          <select aria-label="Template" value={template?.id ?? ''} disabled={busy} onChange={(e) => { if (e.target.value) choose(e.target.value); }}>
            <option value="">Your own chain</option>
            {Array.from(new Set(tables.templates.map((t) => t.stages))).map((name) => (
              <optgroup key={name} label={name}>
                {tables.templates.filter((t) => t.stages === name).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </optgroup>
            ))}
          </select>
        </label>
        <label className="chain-field">
          <span>Add a stage</span>
          <select aria-label="Add a stage" value="" onChange={(e) => { if (e.target.value) onDefinition(addStage(definition, e.target.value, tables)); }}>
            <option value="">Choose</option>
            {tables.kinds.map((k) => <option key={k.kind} value={k.kind}>{k.label} ({k.kind})</option>)}
          </select>
        </label>
        <span className="chain-muted">{template ? template.meaning : 'A template replaces the stages, their settings and the links below.'}</span>
      </div>
      {refused && <p className="chain-error" role="alert">{refused}</p>}
      {failed && <p className="chain-error" role="alert">The chain could not be checked: {failed}</p>}
      <Problems problems={general} />
      <div className="chain-cards">
        {stages.map((s, i) => (
          <StageCard key={s.id} stage={s} first={i === 0} last={i === stages.length - 1} tables={tables} stated={stated} problems={problems.filter((p) => p.stage === s.id)}
            onKind={(kind) => onDefinition(changeKind(definition, i, kind, tables))}
            onMove={(by) => onDefinition(moveStage(definition, i, by, tables))}
            onRemove={() => onDefinition(withoutStages(definition, (x) => x.id === s.id, tables))}
            onSetting={(key, value) => onDefinition(withSetting(definition, s.id, key, value, tables, stated))} />
        ))}
      </div>
      <table className="chain-table">
        <thead><tr><th>What passes</th><th>Stages</th><th>Method</th><th>Band</th></tr></thead>
        <tbody>
          {links.filter((l) => automatic.some((a) => a.quantity === l.quantity) && !strays.includes(l)).map((l) => (
            <tr key={`${l.quantity}/${l.from}/${l.to}`}><td>{labelOf(l.quantity)}</td><td>{l.from} to {l.to}</td><td className="chain-muted">fixed</td><td /></tr>
          ))}
          {possible.map((at) => (
            <LinkRow key={`${at.quantity}/${at.from}/${at.to}`} at={at} link={links.find((l) => sameLink(l, at)) ?? null} label={labelOf(at.quantity)}
              methods={tables.links.find((l) => l.quantity === at.quantity)?.methods ?? []} method={method} band={band} problems={ofLink(at)}
              onChange={(link) => onDefinition(withLink(definition, at, link))} />
          ))}
          {strays.map((l, i) => (
            <tr key={`stray/${i}`}>
              <td>{labelOf(l.quantity)}<Problems problems={ofLink(l)} /></td><td>{l.from} to {l.to}</td><td />
              <td><button type="button" className="ghost-button sm" onClick={() => onDefinition(withLink(definition, l, null))}>Remove link</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
