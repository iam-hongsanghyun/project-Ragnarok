/**
 * Transmission limits in PASA: the regions, what can pass between them, and what they cost in reliability. The settings are the
 * chain settings of group `network`, saved with the project. The backend makes the regions.
 */
import React from 'react';
import { getPasaRegions, type ChainSetting, type ChainSettings, type PasaNetwork, type PasaRegions, type SettingValue } from 'market/structure/stages/chain/api';

const grouped = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: 2 });
const ONLY_WITH: Record<string, string> = { pasaRegionColumn: 'column', pasaRegions: 'auto' };

/** The settings of the regions that count with the chosen way of making them. */
export const usedNetworkSpecs = (specs: ChainSetting[], valueOf: (key: string) => SettingValue | undefined) =>
  specs.filter((s) => s.group === 'network' && (!ONLY_WITH[s.key] || valueOf('pasaNetwork') === ONLY_WITH[s.key]));

function Ties({ ties }: { ties: PasaRegions['ties'] }) {
  if (!ties.length) return <p className="chain-note">Nothing joins two regions.</p>;
  return (
    <table className="chain-table">
      <thead><tr><th>Between</th><th>There (MW)</th><th>Back (MW)</th><th>Assets</th></tr></thead>
      <tbody>
        {ties.map((t) => <tr key={`${t.from}/${t.to}`}><td>{t.from} to {t.to}</td><td>{grouped(t.mw)}</td><td>{grouped(t.backMw)}</td><td>{t.assets.join(', ')}</td></tr>)}
      </tbody>
    </table>
  );
}

export function PasaRegionsPanel({ version, values, busy, sync, settings }: {
  /** Changes when the workbook or a setting changed: what is shown is then out of date. */
  version: unknown;
  values: ChainSettings;
  busy: boolean;
  sync: () => Promise<void>;
  /** The table of the settings. */
  settings: React.ReactNode;
}) {
  const [seen, setSeen] = React.useState<PasaRegions | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [reading, setReading] = React.useState(false);
  React.useEffect(() => { setSeen(null); setProblem(null); }, [version, values]);
  const show = async () => {
    setReading(true);
    setProblem(null);
    try {
      await sync();
      setSeen(await getPasaRegions(values));
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setReading(false);
    }
  };
  return (
    <section className="chain-section">
      <div className="chain-row">
        <h4>Transmission limits in PASA</h4>
        <button type="button" className="ghost-button sm" disabled={busy || reading} onClick={() => void show()}>Show regions</button>
      </div>
      <p className="chain-note">
        Off, PASA sees the system as one bus and misses a shortfall behind a line. With regions it finds the group of regions that lacks most after its imports. Used by the
        reliability target and by the ranking of outage samples, not by the placement of maintenance.
      </p>
      {settings}
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {seen && <p className="chain-note" role="status">{seen.note}</p>}
      {seen && seen.regions.length > 0 && (
        <>
          <table className="chain-table">
            <thead><tr><th>Region</th><th>Buses</th><th>Peak load (MW)</th><th>Generation (MW)</th><th>Storage (MW)</th></tr></thead>
            <tbody>
              {seen.regions.map((r) => (
                <tr key={r.name}>
                  <td><strong>{r.name}</strong></td>
                  <td><details><summary>{r.buses.length}</summary>{r.buses.join(', ')}</details></td>
                  <td>{grouped(r.peakLoadMw)}</td><td>{grouped(r.capacityMw)}</td><td>{grouped(r.storageMw)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Ties ties={seen.ties} />
        </>
      )}
    </section>
  );
}

/** Unserved load of each region, and the cuts that limit supply. */
export function NetworkResult({ network, period }: { network: PasaNetwork; period?: number }) {
  return (
    <>
      <p className="chain-note">
        {period !== undefined && `${period}: `}{network.note} Without them LOLE would be {grouped(network.oneBusLole)} h per year on the same samples. Unserved load is shared between the regions of a
        cut by their load, as far as the network allows.
      </p>
      <table className="chain-table">
        <thead><tr><th>Region</th><th>Unserved (MWh per year)</th><th>Hours short per year</th><th>Peak load (MW)</th><th>Generation (MW)</th></tr></thead>
        <tbody>
          {network.regions.map((r) => (
            <tr key={r.name}><td>{r.name}</td><td>{grouped(r.unservedMwh)}</td><td>{grouped(r.lole)}</td><td>{grouped(r.peakLoadMw)}</td><td>{grouped(r.capacityMw)}</td></tr>
          ))}
        </tbody>
      </table>
      {network.binding.length > 0 && (
        <table className="chain-table">
          <thead><tr><th>What is short</th><th>Hours per year</th><th>Unserved (MWh per year)</th><th>Imports at their limit (MW)</th><th>Through</th></tr></thead>
          <tbody>
            {network.binding.map((c) => (
              <tr key={c.regions.join('/')}>
                <td>{c.all ? 'The whole system: no tie limits' : c.regions.join(', ')}</td><td>{grouped(c.lole)}</td><td>{grouped(c.unservedMwh)}</td>
                <td>{c.importMw === null ? '-' : grouped(c.importMw)}</td><td>{c.assets.join(', ') || '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
