/**
 * Retirement of one part of the system. Generation, renewables and storage each draw this with their own id (src/<part>/retirement): the settings of the part,
 * its units and nothing of the other parts. A value the part does not state is the common one, which can be changed here too.
 */
import React, { useEffect, useState } from 'react';
import { RetirementConfig, RetirementPartConfig, RetirementPartId, RetirementRule } from 'app/types';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import { getRetirementUnits, RetirementUnits } from '../api';
import { Choice, RetirementSection, RetirementSectionProps, Rules } from './Retirement';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface PartRetirementProps extends RetirementSectionProps {
  part: RetirementPartId;
  title: string;
  /** What belongs to the part, in one sentence. */
  owns: React.ReactNode;
  sheets: RetirementRule['component'][];
}

/** `config` with a changed value of one part. An undefined value, or a part with no value left, is the common one again. */
export function withPart(config: RetirementConfig, part: RetirementPartId, patch: Partial<RetirementPartConfig>): RetirementConfig {
  const own = Object.fromEntries(Object.entries({ ...config.parts?.[part], ...patch }).filter(([, v]) => v !== undefined && !(Array.isArray(v) && v.length === 0)));
  const parts = { ...config.parts };
  if (Object.keys(own).length) parts[part] = own; else delete parts[part];
  const next = { ...config };
  if (Object.keys(parts).length) next.parts = parts; else delete next.parts;
  return next;
}

const num = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 1 });

function Units({ part, config }: { part: RetirementPartId; config: RetirementConfig }) {
  const [data, setData] = useState<RetirementUnits | null>(null);
  const [error, setError] = useState('');
  const asked = JSON.stringify(config);
  useEffect(() => {
    let live = true;
    getRetirementUnits(part, JSON.parse(asked) as RetirementConfig)
      .then((d) => { if (live) { setData(d); setError(''); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [part, asked]);
  if (error) return <p className="sg-setting-hint" role="alert">{error}</p>;
  if (!data) return null;
  const info = data.parts[0];
  return (
    <>
      <p className="sg-setting-hint">{info.count} unit(s), {num(info.mw)} MW; {num(info.mayRetireMw)} MW may retire. {data.note}</p>
      {data.units.length > 0 && (
        <table className="sg-table" aria-label={`Units of ${info.label}`}>
          <thead>
            <tr><th>Unit</th><th>Sheet</th><th>Carrier</th><th className="sg-table__num">MW</th><th className="sg-table__num">Built</th><th className="sg-table__num">Lifetime (years)</th>
              <th className="sg-table__num">Fixed cost (per MW and year)</th><th>May retire</th></tr>
          </thead>
          <tbody>
            {data.units.map((u) => (
              <tr key={`${u.component}/${u.name}`}>
                <td>{u.name}</td><td>{u.component}</td><td>{u.carrier}</td><td className="sg-table__num">{num(u.mw)}</td><td className="sg-table__num">{u.buildYear ?? ''}</td>
                <td className="sg-table__num">{u.lifetime ?? ''}</td><td className="sg-table__num" title={u.costColumn ?? undefined}>{u.fixedCostPerMwYear === null ? '' : num(u.fixedCostPerMwYear)}</td>
                <td>{u.mayRetire ? 'yes' : `no: ${u.reason}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function PartRetirement({ part, title, owns, sheets, retirementConfig, onRetirementConfigChange }: PartRetirementProps) {
  const cfg = { ...defaultRetirementConfig(), ...retirementConfig };
  const own = cfg.parts?.[part] ?? {};
  const set = (patch: Partial<RetirementPartConfig>) => onRetirementConfigChange(withPart(cfg, part, patch));
  const on = own.enabled ?? cfg.enabled;
  const selected = (own.units ?? cfg.units) === 'selected';

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>{title}</h3>
        <p>{owns} The run keeps as much of an existing unit as pays its fixed cost per year.</p>
      </header>
      <SectionTabs id={`${part}Retirement`} label={title}>
        <SectionTab id="part" label="This part">
          <Choice label="Mode" value={own.enabled === undefined ? 'common' : own.enabled ? 'on' : 'off'}
            options={[['common', `Common (${cfg.enabled ? 'on' : 'off'})`], ['off', 'Off'], ['on', 'On']]} onChange={(v) => set({ enabled: v === 'common' ? undefined : v === 'on' })} />
          {on && (
            <>
              <Choice label="Units that may retire" value={own.units ?? 'common'}
                options={[['common', `Common (${cfg.units === 'all' ? 'all with a stated cost' : 'selected'})`], ['selected', 'Selected'], ['all', 'All with a stated cost']]}
                onChange={(v) => set({ units: v === 'common' ? undefined : v })} />
              {selected && (
                <>
                  <Rules rules={own.rules ?? []} sheets={sheets} onChange={(rules) => set({ rules })} />
                  <p className="sg-setting-hint">These rules hold for this part and are added to the common ones. <code>can_retire</code> decides for one unit: true or false.</p>
                </>
              )}
              <Choice label="Size of a step" value={own.wholeUnits === undefined ? 'common' : own.wholeUnits ? 'whole' : 'any'}
                options={[['common', `Common (${cfg.wholeUnits ? 'whole units' : 'any MW'})`], ['any', 'Any MW'], ['whole', 'Whole units']]}
                onChange={(v) => set({ wholeUnits: v === 'common' ? undefined : v === 'whole' })} />
            </>
          )}
          <Units part={part} config={cfg} />
        </SectionTab>
        <SectionTab id="common" label="Common values">
          <p className="sg-setting-hint">These values hold for generation, renewables and storage. A part that states its own value uses that one.</p>
          <RetirementSection retirementConfig={cfg} onRetirementConfigChange={onRetirementConfigChange} />
        </SectionTab>
      </SectionTabs>
    </section>
  );
}
