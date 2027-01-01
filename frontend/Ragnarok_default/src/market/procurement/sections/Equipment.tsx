/** DER: what stands at the site, and the builders of the app opened on its bus. Nothing is edited here. */
import React, { useState } from 'react';
import type { PathwayConfig, SheetName, WorkbookModel } from 'app/types';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { usePlace } from 'app/place/place';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';
import { busesOf, SHEETS, standingOn, yearsOf } from '../logic/tables';
import { Header } from './Parts';
import { use } from 'app/register/register';

const ConversionPicker = use('build.ConversionPicker');

export interface EquipmentSectionProps {
  model: WorkbookModel;
  onNavigate: (section: string) => void;
  /** Add a row on this bus and open it in the Model editor. */
  onAddOnBus: (sheet: SheetName, bus: string) => void;
  /** Open "Add a composite" of a part with this bus. */
  onBuildOnBus: (tab: string, bus: string) => void;
  onApplyConversion: (fragment: WorkbookFragment, label: string) => void;
  discountRate: number | null;
  pathwayConfig?: PathwayConfig;
}

/** What makes heat from power or gas. */
const HEAT_MAKERS = ['heat_pump', 'resistive_heater', 'chp'];

export function EquipmentSection({ model, onNavigate, onAddOnBus, onBuildOnBus, onApplyConversion, discountRate, pathwayConfig }: EquipmentSectionProps) {
  const { inCase } = usePlace();
  const several = yearsOf(pathwayConfig).length > 1;
  const sites = (model[SHEETS.sites] ?? []).map((r) => ({ site: String(r.site ?? ''), buses: busesOf(r), gas: String(r.gas_bus ?? '') })).filter((s) => s.buses.length > 0);
  const [at, setAt] = usePersistedState<number>('ui:procurement:equipment', 0);
  const site = sites[Math.min(at, sites.length - 1)];
  const meter = site?.buses[0];
  const busNames = (model.buses ?? []).map((b) => String(b.name ?? '')).filter(Boolean);
  const made = site && busNames.includes(`${site.site} heat`) ? [`${site.site} heat`] : [];
  const [building, setBuilding] = useState(false);
  const standing = site ? standingOn(model, [...site.buses, ...(site.gas ? [site.gas] : []), ...made]) : [];
  // the heat bus that the page Site made, or one of the carrier heat that the equipment of the site feeds
  const heat = made[0] ?? (model.buses ?? []).filter((b) => b.carrier === 'heat').map((b) => String(b.name ?? '')).find((b) => standing.some((r) => r.bus.split(', ').includes(b)));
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
              <thead><tr><th>Name</th><th>Sheet</th><th>Carrier</th><th>Bus</th><th>Size</th>{several && <th>Stands</th>}{inCase && <th />}</tr></thead>
              <tbody>{standing.map((r) => <tr key={`${r.sheet}/${r.name}`}><td>{r.name}</td><td>{r.sheet}</td><td>{r.carrier}</td><td>{r.bus}</td><td>{r.size}</td>{several && <td>{r.sheet === 'loads' ? '' : r.years}</td>}{inCase && <td><button type="button" className="tb-btn tb-btn--muted" aria-label={`Edit ${r.name}`} onClick={() => inCase.openRow(r.sheet, r.name)}>Edit</button></td>}</tr>)}</tbody>
            </table>
          ) : <p className="sg-setting-hint">Nothing stands at the site yet.</p>}
          {several && (
            <p className="sg-setting-hint">
              In several years, build_year is the year in which equipment is built and lifetime how long it stands. To let the run choose when to build, enter one row for each year, with the cost of that year. Blank: it stands in every year.
            </p>
          )}
          <SectionTabs id="procurementEquipment" label={`Add at ${site.site}`}>
          <SectionTab id="power" label="Power">
          <h4>Add on bus {meter}</h4>
          <div className="forge-actions">
            <button type="button" className="tb-btn" onClick={() => onAddOnBus('generators', meter)}>Solar or another generator</button>
            <button type="button" className="tb-btn" onClick={() => onBuildOnBus('storage/plants/composites', meter)}>Battery</button>
            <button type="button" className="tb-btn" onClick={() => onBuildOnBus('generation/plants/composites', meter)}>Composite plant</button>
          </div>
          <p className="sg-setting-hint">
            {inCase
              ? 'A generator and a battery open as a new row of this case; fill in name, size and cost, and the output of solar by hour as p_max_pu. A composite plant can be built only in the project so far. '
              : 'A generator opens as a new row in Model → Editor; fill in its name, size and cost there. A battery and a plant open in the composite builder with this bus chosen. Solar needs its output by hour, from Component → Renewables → Siting or as the series p_max_pu. '}
            For a size the run chooses, set p_nom_extendable and its cost: overnight_cost with lifetime and discount_rate, or capital_cost for the hours of the run.
          </p>
          </SectionTab>
          <SectionTab id="heat" label="Heat and CHP">
            {!heat ? (
              <>
                <p className="sg-setting-hint">The site has no heat demand yet, so there is no heat bus to put equipment on. Add it in Site, Heat and gas.</p>
                <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => onNavigate('procurementSite')}>Open Site</button></div>
              </>
            ) : (
              <>
                <div className="forge-actions">
                  <button type="button" className="tb-btn" onClick={() => onAddOnBus('stores', heat)}>Heat store</button>
                  {!building && <button type="button" className="tb-btn" onClick={() => setBuilding(true)}>Heat pump, electric boiler or CHP</button>}
                </div>
                <p className="sg-setting-hint">A heat store opens as a new row {inCase ? 'of this case' : 'in Model → Editor'}; fill in its size e_nom and its cost there.</p>
                {building && <ConversionPicker
                  key={`${meter}/${heat}/${site.gas}`} model={model} busNames={busNames} discountRate={discountRate ?? undefined} onApply={onApplyConversion}
                  start={{ templates: HEAT_MAKERS, anchorBus: meter, carrierBuses: { heat, ...(site.gas ? { gas: site.gas } : {}) }, fuelSupply: !site.gas }}
                />}
              </>
            )}
          </SectionTab>
          </SectionTabs>
        </>
      )}
    </section>
  );
}
