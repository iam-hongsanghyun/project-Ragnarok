/**
 * Expansion of one part of the system. Generation, renewables, storage and the network each draw this with their own id (src/<part>/expansion): their assets whose
 * size a run chooses, their projects and lines of the actor market, and the limits that concern them. The server says which row belongs to which part.
 */
import React from 'react';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { rowsOf, type OnEdit } from 'market/rules/market_rules/ruleEdits';
import { CarrierGrowthEditor } from '../CarrierGrowthEditor';
import { MARKET_SETTINGS_KEY, type MarketSettings } from 'structure/stages/market_clock/api';
import { saving } from 'structure/stages/market_clock/saving';
import 'structure/stages/market_clock/market-sim.css';
import { CapacityLimitsCard, LIMITS } from '../CapacityLimitsCard';
import { getExpansionRoom, type ExpansionPartId, type ExpansionRoom } from '../api';

export type PartExpansionProps = Pick<SectionProps, 'model' | 'pathwayConfig' | 'onUpdateRow' | 'market'>;
interface Props extends PartExpansionProps {
  part: ExpansionPartId;
  title: string;
  /** What belongs to the part, in one sentence. */
  owns: string;
}

const READS = [LIMITS, 'RAGNAROK_SimProjects', 'RAGNAROK_SimLines', 'RAGNAROK_Sim_state_assets', 'buses', 'carriers', 'generators', 'links', 'processes', 'storage_units', 'stores', 'lines', 'transformers'];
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

export function PartExpansion({ part, title, owns, model, pathwayConfig, onUpdateRow, market }: Props) {
  const [settings] = usePersistedState<MarketSettings>(MARKET_SETTINGS_KEY, {});
  const [room, setRoom] = React.useState<ExpansionRoom | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const saved = React.useCallback(() => saving.current, []);
  const edit: OnEdit = (sheet, ops) => { const sent = market.onEdit(sheet, ops); saving.current = Promise.all([saving.current, sent]); return sent; };
  const year = settings.fromYear ?? null;
  const sheets = READS.map((sheet) => rowsOf(market.model, sheet));

  React.useEffect(() => {
    let live = true;
    saved().then(() => getExpansionRoom(part, year))
      .then((said) => { if (live) { setRoom(said); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [part, year, saved, ...sheets]); // eslint-disable-line react-hooks/exhaustive-deps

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
  const limits = (only?: { rows: readonly number[]; carriers: readonly string[] }) => (
    <>
      <h4>Limits on new capacity in the actor market</h4>
      <CapacityLimitsCard model={market.model} onEdit={edit} settings={settings} saved={saved} only={only} />
    </>
  );

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header"><h3>{title}</h3><p>{owns}</p></header>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {error && !room && (
        <>
          <p className="sg-setting-hint">Which rows belong to this part is not known, so every row is shown.</p>
          {growth()}
          {part !== 'network' && limits()}
        </>
      )}
      {room && (
        <>
          <h4>Assets whose size a run chooses</h4>
          {!room.candidates.length && <p className="sg-setting-hint">None: no asset of this part has <code>p_nom_extendable</code>, <code>s_nom_extendable</code> or <code>e_nom_extendable</code>.</p>}
          <Table label={`Candidates of ${part}`} words={4} heads={['Asset', 'Sheet', 'Carrier', 'Unit', 'Size now', 'At least', 'At most', 'Room']}
            rows={room.candidates.map((c) => [c.name, c.component, c.carrier, c.unit, num(c.size), num(c.least), bound(c.most), bound(c.room)])} />
          {room.projects.length > 0 && <h4>Projects of the actor market</h4>}
          <Table label={`Projects of ${part}`} words={3} heads={['Project', 'Carrier', 'Bus', 'At most (MW)', 'Used (MW)', 'Left (MW)', `Room${room.year === null ? '' : ` in ${room.year}`} (MW)`]}
            rows={room.projects.map((p) => [p.project, p.carrier, p.bus, num(p.most), num(p.used), num(p.left), num(p.room)])} />
          {room.lines.length > 0 && <h4>Lines the actor market may widen</h4>}
          <Table label={`Lines of ${part}`} words={2} heads={['Line', 'Sheet', 'Stated (MW)', 'Added (MW)', 'At most on top (MW)', 'Left (MW)']}
            rows={room.lines.map((l) => [l.line, l.component, num(l.stated), num(l.added), num(l.most), num(l.left)])} />
          {room.growth.length > 0 && growth(room.growth.map((g) => g.row))}
          {part !== 'network' && limits({ rows: room.limits.map((l) => l.row), carriers: room.limitCarriers })}
          {part === 'network' && room.notes.length > 0 && <ul className="msim-list">{room.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        </>
      )}
    </section>
  );
}
