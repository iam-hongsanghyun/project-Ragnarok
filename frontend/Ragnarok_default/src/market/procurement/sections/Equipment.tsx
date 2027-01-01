/** DER: what stands at the site, and the builders of the app opened on its bus. Nothing is edited here. */
import React from 'react';
import type { SheetName, WorkbookModel } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { SHEETS, standingOn } from '../logic/tables';
import { Header } from './Parts';

export interface EquipmentSectionProps {
  model: WorkbookModel;
  onNavigate: (section: string) => void;
  /** Add a row on this bus and open it in the Model editor. */
  onAddOnBus: (sheet: SheetName, bus: string) => void;
  /** Open "Add a composite" of a part with this bus. */
  onBuildOnBus: (tab: string, bus: string) => void;
}

export function EquipmentSection({ model, onNavigate, onAddOnBus, onBuildOnBus }: EquipmentSectionProps) {
  const sites = (model[SHEETS.sites] ?? []).map((r) => ({ site: String(r.site ?? ''), buses: String(r.buses ?? '').split(',').map((b) => b.trim()).filter(Boolean) })).filter((s) => s.buses.length > 0);
  const [at, setAt] = usePersistedState<number>('ui:procurement:equipment', 0);
  const site = sites[Math.min(at, sites.length - 1)];
  const standing = site ? standingOn(model, site.buses) : [];
  const meter = site?.buses[0];
  return (
    <section className="constraints-workspace-section" data-tour="procurement-equipment">
      <Header title="DER">
        Distributed energy resources: own equipment behind the meter, such as solar, a battery or a CHP. It is ordinary equipment of the model on a bus of the site. Where its size may change, the run chooses it.
      </Header>
      {!site && (
        <>
          <p className="sg-setting-hint">There is no site yet, so there is no bus to put equipment on.</p>
          <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => onNavigate('procurementSite')}>Open Site</button></div>
        </>
      )}
      {sites.length > 1 && (
        <div className="forge-actions" role="group" aria-label="Sites">
          {sites.map((s, i) => <button key={s.site} type="button" className={`tb-btn${s === site ? '' : ' tb-btn--muted'}`} aria-pressed={s === site} onClick={() => setAt(i)}>{s.site}</button>)}
        </div>
      )}
      {site && meter && (
        <>
          {standing.length > 0 ? (
            <table className="sg-table" data-table="procurement-equipment">
              <thead><tr><th>Name</th><th>Sheet</th><th>Carrier</th><th>Bus</th><th>Size</th></tr></thead>
              <tbody>{standing.map((r) => <tr key={`${r.sheet}/${r.name}`}><td>{r.name}</td><td>{r.sheet}</td><td>{r.carrier}</td><td>{r.bus}</td><td>{r.size}</td></tr>)}</tbody>
            </table>
          ) : <p className="sg-setting-hint">Nothing stands at the site yet.</p>}
          <h4>Add on bus {meter}</h4>
          <div className="forge-actions">
            <button type="button" className="tb-btn" onClick={() => onAddOnBus('generators', meter)}>Solar or another generator</button>
            <button type="button" className="tb-btn" onClick={() => onBuildOnBus('storage/plants/composites', meter)}>Battery</button>
            <button type="button" className="tb-btn" onClick={() => onBuildOnBus('generation/plants/composites', meter)}>Composite plant</button>
          </div>
          <p className="sg-setting-hint">
            A generator opens as a new row in Model → Editor; fill in its name, size and cost there. A battery and a plant open in the composite builder with this bus chosen. Solar needs its output by hour,
            from Component → Renewables → Siting or as the series p_max_pu. For a size the run chooses, set p_nom_extendable and its cost: overnight_cost with lifetime and discount_rate, or capital_cost for the hours of the run.
          </p>
        </>
      )}
    </section>
  );
}
