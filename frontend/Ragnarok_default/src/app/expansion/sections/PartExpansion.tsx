/**
 * Expansion of one part of the system. Generation, renewables, storage and the network each draw this with their own id (src/<part>/expansion): their assets whose
 * size a run chooses, their projects and lines of the actor market, and the limits that concern them. The server says which row belongs to which part.
 */
import React from 'react';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { saving } from 'app/utils/saving';
import { CarrierGrowthEditor } from '../CarrierGrowthEditor';
import '../expansion.css';
import { getExpansionRoom, type ExpansionPartId, type ExpansionRoom } from '../api';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export type PartExpansionProps = Pick<SectionProps, 'model' | 'pathwayConfig' | 'onUpdateRow' | 'market'>;
/** What the actor market gives a part (`market/market/companies/build_limits/useMarketLimits`). */
export interface PartMarket {
  /** First year of its run settings, whose room is shown; null: not stated. */
  firstYear: number | null;
  /** The limits on new capacity: all, or those of the part. Not stated: the part has none, and the notes of the server are shown here. */
  limits?: (only?: { rows: readonly number[]; carriers: readonly string[] }) => React.ReactNode;
}
interface Props extends PartExpansionProps, PartMarket {
  part: ExpansionPartId;
  title: string;
  /** What belongs to the part, in one sentence. */
  owns: string;
}

const READS = ['RAGNAROK_SimBuildLimits', 'RAGNAROK_SimProjects', 'RAGNAROK_SimLines', 'RAGNAROK_Sim_state_assets', 'buses', 'carriers', 'generators', 'links', 'processes', 'storage_units', 'stores', 'lines', 'transformers'];
const num = (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 });
const bound = (v: number | null) => (v === null ? 'no limit' : num(v));

/** A table; nothing where there is no row. The columns after the first `words` hold numbers. */
function Table({ label, heads, rows, words }: { label: string; heads: string[]; rows: string[][]; words: number }) {
  if (!rows.length) return null;
  const side = (i: number) => (i < words ? undefined : 'sg-table__num');
  return (
    <table className="sg-table" aria-label={label}>
      <thead><tr>{heads.map((h, i) => <th key={h} className={side(i)}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((r) => <tr key={r.slice(0, 2).join('/')}>{r.map((c, i) => <td key={heads[i]} className={side(i)}>{c}</td>)}</tr>)}</tbody>
    </table>
  );
}

export function PartExpansion({ part, title, owns, model, pathwayConfig, onUpdateRow, market, firstYear, limits }: Props) {
  const [room, setRoom] = React.useState<ExpansionRoom | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const sheets = READS.map((sheet) => market.model[sheet]);

  React.useEffect(() => {
    let live = true;
    saving.current.then(() => getExpansionRoom(part, firstYear))
      .then((said) => { if (live) { setRoom(said); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [part, firstYear, ...sheets]); // eslint-disable-line react-hooks/exhaustive-deps

  const growth = (only?: readonly number[]) => (
    <>
      <h4>Growth limits: new capacity per investment period, by carrier</h4>
      <p className="sg-setting-hint">
        <code>max_growth</code> is the most new capacity (MW) in an investment period; <code>max_relative_growth</code> adds this share of what was new in the period before, and does nothing
        where <code>max_growth</code> is empty. Both are columns of the <code>carriers</code> sheet. Empty: no limit. They bind in a run with several investment periods only.
      </p>
      <CarrierGrowthEditor carriers={model.carriers ?? []} pathwayEnabled={pathwayConfig.enabled} only={only} onSet={(row, key, value) => onUpdateRow('carriers', row, key, value)} />
    </>
  );
  const marketLimits = (only?: { rows: readonly number[]; carriers: readonly string[] }) => limits && (
    <>
      <h4>Limits on new capacity in the actor market</h4>
      {limits(only)}
    </>
  );

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header"><h3>{title}</h3><p>{owns}</p></header>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {error && !room && <p className="sg-setting-hint">Which rows belong to this part is not known, so every row is shown.</p>}
      {(room || error) && (
        <SectionTabs id={`${part}Expansion`} label={title}>
          {room && (
            <SectionTab id="assets" label="Assets">
              <h4>Assets whose size a run chooses</h4>
              {!room.candidates.length && <p className="sg-setting-hint">None: no asset of this part has <code>p_nom_extendable</code>, <code>s_nom_extendable</code> or <code>e_nom_extendable</code>.</p>}
              <Table label={`Candidates of ${part}`} words={4} heads={['Asset', 'Sheet', 'Carrier', 'Unit', 'Size now', 'At least', 'At most', 'Room']}
                rows={room.candidates.map((c) => [c.name, c.component, c.carrier, c.unit, num(c.size), num(c.least), bound(c.most), bound(c.room)])} />
            </SectionTab>
          )}
          {(!room || room.growth.length > 0) && <SectionTab id="growth" label="Growth limits">{growth(room?.growth.map((g) => g.row))}</SectionTab>}
          {(limits || (room && (room.projects.length > 0 || room.lines.length > 0 || room.notes.length > 0))) && (
            <SectionTab id="market" label="Actor market">
              {room && (
                <>
                  {room.projects.length > 0 && <h4>Projects of the actor market</h4>}
                  <Table label={`Projects of ${part}`} words={3} heads={['Project', 'Carrier', 'Bus', 'At most (MW)', 'Used (MW)', 'Left (MW)', `Room${room.year === null ? '' : ` in ${room.year}`} (MW)`]}
                    rows={room.projects.map((p) => [p.project, p.carrier, p.bus, num(p.most), num(p.used), num(p.left), num(p.room)])} />
                  {room.lines.length > 0 && <h4>Lines the actor market may widen</h4>}
                  <Table label={`Lines of ${part}`} words={2} heads={['Line', 'Sheet', 'Stated (MW)', 'Added (MW)', 'At most on top (MW)', 'Left (MW)']}
                    rows={room.lines.map((l) => [l.line, l.component, num(l.stated), num(l.added), num(l.most), num(l.left)])} />
                </>
              )}
              {marketLimits(room ? { rows: room.limits.map((l) => l.row), carriers: room.limitCarriers } : undefined)}
              {room && !limits && room.notes.length > 0 && <ul className="expansion-notes">{room.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
            </SectionTab>
          )}
        </SectionTabs>
      )}
    </section>
  );
}
